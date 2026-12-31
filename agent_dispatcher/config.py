"""Read the configuration file and check every value before anything starts."""

import os
import re
import tomllib
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path

from agent_dispatcher import guides

CONFIG_DIR = Path("~/.config/agent-dispatcher")
STATE_DIR = Path("~/.local/state/agent-dispatcher")
COMMON = "common"  # the name of the file with what holds for all Dispatchers of the PC
# A Worker never gets these, not even when the configuration names them.
PRIVATE = (CONFIG_DIR, STATE_DIR, Path("~/.ssh"), Path("~/.claude"), Path("~/.config/gh"), Path("~/.gnupg"))


class ConfigError(Exception):
    """The configuration cannot be used. The message has one line for each problem."""


def text(pattern=r".*\S.*", hint="空ではない文字列"):
    def check(value):
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise ValueError(f"{hint}を書いてください")
        return value

    return check


def number(low, high):
    def check(value):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{low}から{high}までの整数を書いてください")
        return value

    return check


def listed(check_item, at_least=0):
    def check(value):
        if not isinstance(value, list) or len(value) < at_least:
            raise ValueError("一覧を書いてください" + (f"({at_least}件以上)" if at_least else ""))
        return tuple(check_item(item) for item in value)

    return check


def headings(value):
    if not isinstance(value, dict) or not value:
        raise ValueError("Issueの型と見出しの組を書いてください")
    return {name: text()(heading) for name, heading in value.items()}


def shared_path(value):
    """Check a path that the Worker may use. It must not reveal private folders."""
    path = Path(text()(value)).expanduser()
    if not path.is_absolute() or re.search(r"[*?\[\]]", value):
        raise ValueError(f"{value}: /か~で始まる、記号*?[]のないパスを書いてください")
    path = path.resolve()
    for private in (Path.home(), *(item.expanduser().resolve() for item in PRIVATE)):
        if private.is_relative_to(path) or (private != Path.home() and path.is_relative_to(private)):
            raise ValueError(f"{value}: 認証情報のある場所が見えてしまうので、使えません")
    return path


def private_path(value):
    return Path(text()(value)).expanduser()


def setting(check, default=MISSING):
    if isinstance(default, dict):
        return field(default_factory=lambda: dict(default), metadata={"check": check})
    if isinstance(default, Path):  # the home folder is looked up when the configuration is read
        return field(default_factory=default.expanduser, metadata={"check": check})
    if callable(default):
        return field(default_factory=default, metadata={"check": check})
    return field(default=default, metadata={"check": check})


def pattern(value):
    try:
        found = re.compile(text()(value)).search("")
    except re.error as error:
        raise ValueError(f"{value}: 正規表現として読めません: {error}") from None
    if found:
        raise ValueError(f"{value}: 空の文字列にも一致するので、使えません")
    return value


REPOSITORY = text(r"[A-Za-z0-9-]+/(?!\.+$)[A-Za-z0-9._-]+", "所有者/リポジトリの形の名前")
SKILLS = text("|".join(guides.CHOICES), f"{'、'.join(guides.CHOICES)}のどれか")
HOST = text(r"(\*\.)?([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", "example.comか*.example.comの形のホスト名")


@dataclass(frozen=True)
class Limits:
    workers: int = setting(number(1, 16), 2)
    starts_per_day: int = setting(number(1, 100), 40)
    waiting_for_review: int = setting(number(1, 100), 3)
    task_minutes: int = setting(number(1, 1440), 60)
    memory_gb: int = setting(number(1, 1024), 6)
    check_seconds: int = setting(number(10, 3600), 60)
    retries: int = setting(number(0, 10), 2)
    stop_at_5h_percent: int = setting(number(1, 100), 90)
    stop_at_week_percent: int = setting(number(1, 100), 80)


@dataclass(frozen=True)
class Sandbox:
    read: tuple[Path, ...] = setting(listed(shared_path), ())
    write: tuple[Path, ...] = setting(listed(shared_path), ())
    hosts: tuple[str, ...] = setting(listed(HOST), ())


@dataclass(frozen=True)
class Verify:
    name: str = setting(text())
    command: str = setting(text())
    not_run: str | None = setting(text(), None)


@dataclass(frozen=True)
class Config:
    repository: str = setting(REPOSITORY)
    approvers: tuple[str, ...] = setting(listed(text(r"[A-Za-z0-9-]+", "GitHubのアカウント名"), at_least=1))
    requirement_files: tuple[str, ...] = setting(listed(text()), ())
    acceptance_headings: dict[str, str] = setting(
        headings, {"Feature": "Acceptance Criteria", "Bug": "期待した動作", "Task": "完了の条件"}
    )
    secret_patterns: tuple[str, ...] = setting(listed(pattern), ())
    skills: str = setting(SKILLS, guides.NONE)
    github_token_file: Path = setting(private_path, CONFIG_DIR / "github-token")
    claude_token_file: Path = setting(private_path, CONFIG_DIR / "claude-token")
    limits: Limits = field(default_factory=Limits)
    sandbox: Sandbox = field(default_factory=Sandbox)
    verify: tuple[Verify, ...] = ()

    @property
    def secret_rules(self):
        """The arguments of redact.Rules, as JSON can hold them. The tokens stay in their files."""
        files = [str(self.github_token_file), str(self.claude_token_file)]
        return {"token_files": files, "patterns": list(self.secret_patterns)}

    @property
    def state_dir(self):
        return STATE_DIR.expanduser() / self.repository.replace("/", "--")


def common_file() -> Path:
    return CONFIG_DIR.expanduser() / f"{COMMON}.toml"


def pc_memory() -> int:
    """Return the memory of this PC in GiB, rounded down. Under WSL2 it is what the PC gives to WSL2."""
    return max(1, os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // 2**30)


@dataclass(frozen=True)
class Common:
    """What holds for all Dispatchers of the PC together."""

    memory_gb: int = setting(number(1, 1024), pc_memory)


def read_table(cls, table, where, problems):
    """Make a cls from a TOML table. Adds to problems instead of stopping at the first one."""
    if not isinstance(table, dict):
        problems.append(f"{where}: 表として書いてください")
        return None
    known = {item.name: item for item in fields(cls)}
    problems += [f"{where}{key}: 知らない項目です" for key in table if key not in known]
    values = {}
    for name, item in known.items():
        if name not in table:
            if item.default is MISSING and item.default_factory is MISSING:
                problems.append(f"{where}{name}: 必ず書いてください")
        elif name in ("limits", "sandbox"):
            values[name] = read_table({"limits": Limits, "sandbox": Sandbox}[name], table[name], f"{name}.", problems)
        elif name == "verify":
            rows = table[name] if isinstance(table[name], list) else [table[name]]
            values[name] = tuple(read_table(Verify, row, f"verify[{i}].", problems) for i, row in enumerate(rows, 1))
        else:
            try:
                values[name] = item.metadata["check"](table[name])
            except ValueError as error:
                problems.append(f"{where}{name}: {error}")
    return None if problems else cls(**values)


def targets() -> list[Path]:
    """Return the configuration files of the target repositories."""
    return sorted(path for path in CONFIG_DIR.expanduser().glob("*.toml") if path.stem != COMMON)


def find(name=None):
    """Return the configuration file for --config, or the only one there is."""
    folder = CONFIG_DIR.expanduser()
    if name:
        path = Path(name).expanduser() if "/" in name or name.endswith(".toml") else folder / f"{name}.toml"
        if path.resolve() == common_file().resolve():
            raise ConfigError(f"{path}: 共通の設定ファイルなので、対象リポジトリの設定として使えません")
        if not path.is_file():
            raise ConfigError(f"設定ファイルがありません: {path}")
        return path
    found = targets()
    if len(found) != 1:
        names = "、".join(path.stem for path in found)
        raise ConfigError(
            f"--configで設定を選んでください: {names}" if found else f"設定ファイルがありません: {folder}/<名前>.toml"
        )
    return found[0]


def check_repository(name: str) -> None:
    try:
        REPOSITORY(name)
    except ValueError as error:
        raise ConfigError(f"{name}: {error}") from None


def load(path):
    return parse(_content(path), path)


def load_common() -> Common:
    """Return what holds for all Dispatchers of this PC. The file need not exist."""
    path = common_file()
    return _parse(Common, _content(path), path) if path.exists() else Common()


def _content(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path}: 読めません: {error}") from None


def parse(content: str, path: Path) -> Config:
    """Check the text of a configuration. path is only for the messages."""
    return _parse(Config, content, path)


def _parse[T](cls: type[T], content: str, path: Path) -> T:
    try:
        table = tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path}: 読めません: {error}") from None
    problems = []
    config = read_table(cls, table, "", problems)
    if problems:
        raise ConfigError("\n".join(f"{path}: {problem}" for problem in problems))
    return config


def read_token(path):
    """Return the token in a file that only its owner can read."""
    path = Path(path).expanduser()
    try:
        mode, token = path.stat().st_mode, path.read_text(encoding="utf-8").strip()
    except OSError:
        raise ConfigError(f"トークンのファイルがありません: {path}") from None
    if mode & 0o077:
        raise ConfigError(f"トークンのファイルを、ほかの人も読めます。chmod 600 {path} を実行してください")
    return check_token(token, path)


def check_token(token: str, where: object) -> str:
    """Return a token that has the form of one. The message never contains it."""
    if not re.fullmatch(r"[\x21-\x7e]+", token):
        raise ConfigError(f"トークンの形ではありません: {where}")
    return token
