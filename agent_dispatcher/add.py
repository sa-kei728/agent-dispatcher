"""Prepare a target repository: its configuration, its tokens, its labels, and its service.

It asks everything first, then shows what it will make, and changes nothing before the developer agrees. What exists stays as it is.
"""

import getpass
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from agent_dispatcher import config as configuration
from agent_dispatcher.config import CONFIG_DIR, Config, ConfigError
from agent_dispatcher.github import GitHub, Label, connect
from agent_dispatcher.tasks import CHAT, HIGH, LOW, READY
from agent_dispatcher.worker import MINIMUM, PROGRAMS, program, systemctl, version

NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*(?<!\.toml)"  # of a configuration, and of its service
UNIT = Path("~/.config/systemd/user/agent-dispatcher@.service")
LINGER = Path("/var/lib/systemd/linger")
PERMISSIONS = {"contents": "write", "issues": "write", "pull_requests": "write"}
TOKEN_FORM = "https://github.com/settings/personal-access-tokens/new?"
TOKEN_DAYS = 90
TOKEN_NAME_LENGTH = 40  # GitHub takes no longer name
CLAUDE_TOKEN = "sk-ant-oat"  # how the token begins. The login code of the browser looks like a token too
SRT_BEFORE = "2026-12-28"  # npm takes no version from this day (UTC) or later, also of what srt needs
HOW = {
    "srt": f"npm install --global --prefix ~/.local --before {SRT_BEFORE} @anthropic-ai/sandbox-runtime@{'.'.join(map(str, MINIMUM['srt']))}",
    "claude": "curl -fsSL https://claude.ai/install.sh | bash",
} | {name: f"sudo apt-get install {package}" for name, package in PROGRAMS.items()}
# The Dispatcher reads the first four. The agents in chat sessions use the last three.
LABELS = (
    Label(READY, "0E8A16", "Approved for the Agent Dispatcher"),
    Label(HIGH, "B60205", "Starts before the other issues"),
    Label(LOW, "C2E0C6", "Starts after the other issues"),
    Label(CHAT, "1D76DB", "An agent in a chat session works on it"),
    Label("needs:user", "D93F0B", "Waits for an answer of the user"),
    Label("user:todo", "FBCA04", "Only the user can do it, and it can wait"),
)


class AddError(Exception):
    """The repository is not ready. The same command can be used again."""


@dataclass(frozen=True)
class Token:
    name: str
    path: Path
    how: str
    begins: str = ""

    @property
    def missing(self) -> str:
        return f"{self.name}がありません: {self.path}\n  用意の仕方: {self.how}"

    def ask(self) -> str:
        """Read the token without showing it."""
        print(self.missing)
        value = answer(getpass.getpass, f"{self.name}を貼り付けてください(表示しません): ")
        if not value:
            raise ConfigError(self.missing)
        if not value.startswith(self.begins):
            raise ConfigError(f"{self.name}は、{self.begins}で始まります。ほかのものを貼り付けています")
        return configuration.check_token(value, self.name)


@dataclass(frozen=True)
class Target:
    """What the command prepares. config is None when there is no configuration yet."""

    repository: str
    name: str
    path: Path
    config: Config | None

    @property
    def tokens(self) -> tuple[Token, Token]:
        folder = CONFIG_DIR.expanduser()
        github = self.config.github_token_file if self.config else folder / f"github-token-{self.name}"
        claude = self.config.claude_token_file if self.config else folder / "claude-token"
        owner, name = self.repository.split("/")
        form = {
            "name": f"agent-dispatcher {name}"[:TOKEN_NAME_LENGTH],
            "target_name": owner,
            "expires_in": TOKEN_DAYS,
        } | PERMISSIONS
        return (
            Token("GitHubのトークン", github,
                  f"{TOKEN_FORM}{urlencode(form)} を開き、Repository accessでOnly select repositoriesを選んで、{self.repository}だけを選ぶ"),
            Token("Claudeのトークン", claude, "別の端末でclaude setup-tokenを実行する", CLAUDE_TOKEN),
        )  # fmt: skip


def answer(read: Callable[[str], str], question: str) -> str:
    try:
        return read(question).strip()
    except (EOFError, KeyboardInterrupt):
        raise AddError("\n途中でやめました。何も変えていません") from None


def check_computer() -> None:
    """Name everything that is missing on this computer at once, with the command that brings it."""
    missing = []
    for name in (*PROGRAMS, *MINIMUM):
        try:
            version(name) if name in MINIMUM else program(name)
        except ConfigError as error:
            missing.append(f"{error}\n  用意の仕方: {HOW[name]}")
    if not UNIT.expanduser().is_file():
        missing.append("サービスが入っていません\n  用意の仕方: Agent Dispatcherのcloneで、sh scripts/install.sh")
    if missing:
        raise AddError("\n".join(missing))


def locate(repository: str, name: str | None) -> Target:
    """Find the configuration of a repository, or a free name for a new one."""
    configuration.check_repository(repository)
    folder = CONFIG_DIR.expanduser()
    known = {path.stem: configuration.load(path) for path in configuration.targets()}
    for stem, config in known.items():
        if config.repository.lower() == repository.lower():
            if name not in (None, stem):
                raise ConfigError(f"{repository}の設定は、もう別の名前であります: {stem}")
            return Target(config.repository, stem, folder / f"{stem}.toml", config)
    name = name or repository.split("/")[1]
    if not re.fullmatch(NAME, name) or name == configuration.COMMON:
        raise ConfigError(f"{name}: 設定の名前に使えません。--config <名前> を、addの前に付けてください")
    if name in known:
        raise ConfigError(
            f"{name}は、{known[name].repository}の設定の名前です。--config <別の名前> を、addの前に付けてください"
        )
    return Target(repository, name, folder / f"{name}.toml", None)


def get_tokens(target: Target) -> tuple[dict[Token, str], list[Token]]:
    """Return all tokens, and which of them are new. Asks for those without a file."""
    new = [token for token in target.tokens if not token.path.exists()]
    if new and not sys.stdin.isatty():
        raise ConfigError("\n".join(token.missing for token in new))
    return {
        token: token.ask() if token in new else configuration.read_token(token.path) for token in target.tokens
    }, new


def write_config(target: Target, approver: str) -> str:
    """Return the text of a new configuration. What it leaves out has its default."""
    command = answer(input, "検証コマンド。Workerの変更を確かめるもの(空なら、後で設定ファイルに書く): ")
    values = {
        "repository": target.repository,
        "approvers": [approver],
        "github_token_file": str(CONFIG_DIR / target.tokens[0].path.name),
    }
    lines = [f"{name} = {json.dumps(value, ensure_ascii=False)}" for name, value in values.items()]
    if command:
        lines += ["", "[[verify]]", 'name = "tests"', f"command = {json.dumps(command, ensure_ascii=False)}"]
    text = "\n".join(lines) + "\n"
    configuration.parse(text, target.path)  # before anything is written
    return text


def confirm(target: Target, approver: str | None, new: list[Token], labels: list[Label]) -> None:
    """Show what will be made, and go on only when the developer agrees."""
    files = [f"設定ファイル: {target.path}(許可者: {approver})"] if approver else []
    files += [f"{token.name}のファイル: {token.path}" for token in new]
    if labels:
        files.append(f"{target.repository}のラベル: {'、'.join(label.name for label in labels)}")
    print("作るもの" if files else "作るものはありません。足りないものはすべてあります")
    for line in files:
        print(f"  {line}")
    print(
        f"確かめた後に起動するもの\n  サービス{service(target.name)}。{READY}の付いたIssueを始めます\nすでにあるファイルとラベルは変えません"
    )
    if not sys.stdin.isatty():
        raise AddError("端末がないので、進めてよいかを聞けません。何も変えていません")
    if answer(input, "進めますか? [y/N]: ").lower() not in ("y", "yes"):
        raise AddError("何も変えていません")


def save(path: Path, text: str) -> None:
    """Write a new file that only the user can read. Never overwrites one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        file.write(text)


def prepare(repository: str, name: str | None) -> tuple[str, Config]:
    """Make what a repository needs and does not have. Return the name of its configuration, and the configuration."""
    check_computer()
    target = locate(repository, name)
    tokens, new = get_tokens(target)
    github: GitHub = connect(tokens[target.tokens[0]], target.repository)
    present = {label.lower() for label in github.labels()}
    labels = [label for label in LABELS if label.name.lower() not in present]
    approver = None if target.config else github.viewer()
    text = write_config(target, approver) if approver else ""
    confirm(target, approver, new, labels)
    github.create_labels(labels)  # first, so that a token without the permission is not kept
    for token in new:
        save(token.path, tokens[token])
    if text:
        save(target.path, text)
    return target.name, configuration.load(target.path)


def service(name: str) -> str:
    return f"agent-dispatcher@{name}"


def start_service(name: str) -> None:
    for words in (("daemon-reload",), ("enable", "--now", service(name))):
        done = systemctl(*words)
        if done.returncode:
            raise AddError(f"サービスを起動できません: {done.stderr.strip()}")
    print(f"サービス{service(name)}を起動しました。状態は、agent-dispatcher --config {name} status で分かります")
    if not (LINGER / getpass.getuser()).exists():
        print('ログアウトした後も動かすには、sudo loginctl enable-linger "$USER" を1回実行してください')
