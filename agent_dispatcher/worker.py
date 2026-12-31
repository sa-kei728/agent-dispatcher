"""Run a Worker in its sandbox, as a systemd unit that outlives the Dispatcher, and read what it reported."""

import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agent_dispatcher import guides
from agent_dispatcher.config import CONFIG_DIR, PRIVATE, STATE_DIR, ConfigError, read_token
from agent_dispatcher.shared import FIVE_HOURS, WEEK, Told
from agent_dispatcher.store import Kind
from agent_dispatcher.workspace import fetch_news

HERE = Path(__file__).resolve().parent
CLAUDE_HOST = "api.anthropic.com"
UNUSED_HOSTS = ("example.com", "example.org", "example.net")  # the probe tries one that is not allowed
TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
HIDDEN = ("/home", "/mnt", "/root", "/run", "/tmp")  # all places of Unix sockets, see D-012
# The other programs that a Worker needs, each with its package in Ubuntu.
PROGRAMS = {
    "git": "git",
    "bwrap": "bubblewrap",
    "socat": "socat",
    "rg": "ripgrep",
    "python3": "python3",
    "systemd-run": "systemd",
}
MINIMUM = {"claude": (2, 1, 358), "srt": (0, 0, 84)}
WINDOWS_PROGRAM = Path("/mnt/c/Windows/System32/cmd.exe")
STOP_SECONDS = 30
SYSTEMD_TRIES, SYSTEMD_PAUSE = 5, 1  # seconds between two tries
NEWS = (
    "default.bundle"  # newer commits of the default branch and of the task's branch on GitHub, for a folder that exists
)

TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}


def record_schema(**properties):
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


REPORT_SCHEMA = record_schema(
    outcome={"enum": ["done", "needs_decision", "failed"]},
    summary=TEXT,
    pull_request={"anyOf": [record_schema(title=TEXT, body=TEXT), {"type": "null"}]},
    questions=TEXTS,
    unverified=TEXTS,
    follow_ups={
        "type": "array",
        "items": record_schema(type={"enum": ["Bug", "Feature", "Task"]}, title=TEXT, body=TEXT),
    },
)

PROMPT = """\
GitHubのIssue #{number}の作業を、このリポジトリで行ってください。

- Issueの内容: {folder}/issue.md
- 許可した人のコメント: {folder}/comments.md
- 今あるIssueの一覧: {folder}/issues.md

進め方:
- 初めに受け入れ条件を読み、足りないか、矛盾していないかを確かめる。このリポジトリのルールに従って実装し、テストし、今のブランチ{branch}にコミットする。コミットしていない変更を残さない。
- 無人で動いているので、答える人はいない。質問や、多くのsubagentを使うスキルの提案で、返事を待たない。
- 要求か受け入れ条件の意味を変える必要があるときや、開発者の判断が必要なときは、作業をやめて、outcomeをneeds_decisionにし、questionsに質問を書く。
- .github/workflows/の下のファイルを変えない。変えたコミットは、GitHubにpushを断られる。受け入れ条件を満たすのに要るときは、作業をやめて、outcomeをneeds_decisionにし、questionsに、どのファイルをどう変える必要があるかを書く。要らないときは、変えずに作業を終え、変えたい内容をfollow_upsに書く。
- ghとpushは使えない。PRの題名と本文はpull_requestに、確かめていないことと理由はunverifiedに書く。
- 対象外で見つけた課題はfollow_upsに書く。bodyは、このリポジトリのIssueのフォーム(.github/ISSUE_TEMPLATE)があれば、その項目を見出しにする。
"""
AGAIN = """
この作業は続きです。前の実行の変更が、このブランチに残っていることがあります。先に`git log`と`git status`で確かめてください。
既定のブランチの最新は`origin/{default}`です。競合するときは、取り込んで直してください。コミット済みの履歴は書き換えないでください。
"""
MOVED = """
GitHubの{branch}に、この作業領域にないコミットがあり、自動では取り込めませんでした。最新は`origin/{branch}`です。
ほかの作業の前に、コミットしていない変更や途中のマージを片付けてから`git merge origin/{branch}`で取り込み、競合を直してください。取り込まないと、PRを更新できません。
"""
REMOVE = """
前の実行は、GitHubがpushを断るワークフローを変えたので失敗しました: {workflows}
ほかの作業の前に、このブランチのコミットに変更が残っていないかを確かめ、残っていれば除いてください。後のコミットで元に戻すだけでは足りません。途中のどのコミットにも残さないでください。
そのために、まだpushしていないコミットに限り、作り直してかまいません。`origin/{default}`と、あれば`origin/{branch}`にあるコミットは、作り直さないでください。変更のうち、ワークフローのほかは残してください。
その変更が要るときは、`origin/{default}`に入っていれば取り込み、入っていなければneeds_decisionを報告してください。
"""
REVIEW = """
このブランチには、レビュー中のPRがあります。許可した人のレビューは{folder}/review.mdにあります。指摘に対応するコミットを加えてください。
"""
GO_ON = "作業が途中で中断しました。続きから進めてください。指示と報告の形式は、前と同じです。\n"
TIME = """
時間:
- この回は{start}に始まり、{minutes}分の上限で、{end}に強制終了される。報告の前に終了されると、失敗になる。今の時刻は`date`で確かめる。
- 動く変更ができたら、長いテストや測定の前にコミットする。長いテストや測定は、残りの時間に収まる回数にする。
- {wrap_up}を過ぎたら、新しいことを始めず、コミットして報告する。確かめていないことと理由はunverifiedに書く。作業が残っていれば、outcomeをfailedにし、残りをsummaryに書く。
"""
WRAP_UP_MINUTES = 10  # how long before the limit a Worker starts nothing new
TRANSIENT_ERRORS = ("overloaded_error", "api_error")
AUTH_ERRORS = ("authentication_error", "permission_error", "billing_error")


def times(start: datetime, minutes: int) -> dict[str, str | int]:
    """Return what TIME says about a run. With a short limit, half of it is left for the end."""
    end = start + timedelta(minutes=minutes)
    wrap_up = end - timedelta(minutes=min(WRAP_UP_MINUTES, minutes / 2))
    shown = {
        name: at.isoformat(timespec="seconds") for name, at in (("start", start), ("end", end), ("wrap_up", wrap_up))
    }
    return shown | {"minutes": minutes}


class IsolationError(Exception):
    """The sandbox does not hold. No Worker may start."""


@dataclass(frozen=True)
class End:
    """How the unit ended, as systemd saw it."""

    result: str
    code: str
    status: str
    at: datetime


@dataclass(frozen=True)
class Outcome:
    """What a Worker left. Without a kind, there are changes to verify."""

    kind: Kind | None
    reason: str
    result: dict = field(default_factory=dict)  # what to keep about the run
    usage: tuple[Told, ...] = ()  # the last value of each window
    until: int | None = None  # when the limit of Claude ends, if that is known
    at: str | None = None  # when Claude Code told the result


@dataclass(frozen=True)
class Check:
    """The result of one command that verifies the changes."""

    name: str
    result: str  # one of the three below
    detail: str = ""
    first: str = ""  # why the first run failed, when this is the result of the second

    PASSED, SKIPPED, FAILED = "成功", "未確認", "失敗"
    TIME, MEMORY = "時間切れ", "メモリ不足"

    @property
    def may_run_again(self):
        """A second run after a limit would most likely end the same way, and take as long."""
        return self.result == self.FAILED and self.detail not in (self.TIME, self.MEMORY)


def search_path():
    return f"{os.environ.get('PATH', '')}:{Path('~/.local/bin').expanduser()}"


def program(name):
    found = shutil.which(name, path=search_path())
    if not found:
        raise ConfigError(f"{name}が見つかりません")
    return Path(found)


def version(name):
    """Return the version of claude or srt, and raise ConfigError when it is too old."""
    try:
        done = subprocess.run([program(name), "--version"], capture_output=True, text=True, timeout=30,
                              env=os.environ | {"PATH": search_path()})  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        raise ConfigError(f"{name}を起動できません") from None
    found = re.search(r"\d+\.\d+\.\d+", done.stdout)
    if not found:
        raise ConfigError(f"{name}の版が分かりません")
    if tuple(map(int, found[0].split("."))) < MINIMUM[name]:
        raise ConfigError(f"{name}が古すぎます: {found[0]}。{'.'.join(map(str, MINIMUM[name]))}以降にしてください")
    return found[0]


def systemctl(*args):
    """Run a command that can be repeated. systemd is sometimes out of reach for a moment, which is exit code 1."""
    for left in reversed(range(SYSTEMD_TRIES)):
        done = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=60)
        if done.returncode != 1 or not left:
            return done
        time.sleep(SYSTEMD_PAUSE)


class Workers:
    def __init__(self, config):
        self.config = config
        self.state = config.state_dir

    def unit(self, number):
        return f"agent-dispatcher-{self.config.repository.replace('/', '--')}-issue-{number}.service"

    def input(self, number):
        """The folder with the files for a Worker. The Worker can read it but not change it."""
        return self.state / "input" / str(number)

    def logs(self, run):
        return self.state / "logs" / str(run.issue) / str(run.id)

    def check_logs(self, run, place, check, again):
        """The folder for one run of a verification command. For another commit or configuration it is another one."""
        words = json.dumps([check.name, check.command, check.not_run, run.result.get("commit")])
        return (
            self.logs(run)
            / f"verify-{place}-{hashlib.sha256(words.encode()).hexdigest()[:8]}{'-again' if again else ''}"
        )

    def socket_folder(self, number):
        """The TMPDIR of srt. The path of a Unix socket has at most 107 characters, so this one is short."""
        name = hashlib.sha256(self.unit(number).encode()).hexdigest()[:8]
        return STATE_DIR.expanduser() / "s" / name

    def srt_settings(self, number, work, with_token):
        sandbox = self.config.sandbox
        package = program("srt").resolve().parent.parent
        claude = program("claude").resolve().parent
        opaque = [host for host in sandbox.hosts if not (host.startswith("*") and CLAUDE_HOST.endswith(host[1:]))]
        settings = {
            "network": {"allowedDomains": [CLAUDE_HOST, *sandbox.hosts], "deniedDomains": [], "allowAllUnixSockets": True},
            "filesystem": {
                "denyRead": sorted({*HIDDEN, str(Path.home())}),
                "allowRead": [str(path) for path in (work, self.input(number), self.socket_folder(number), package, claude,
                                                     *sandbox.read, *sandbox.write)],
                "allowWrite": [str(work), *map(str, sandbox.write)],
                "denyWrite": [],
            },
        }  # fmt: skip
        if with_token:  # the Worker sees a stand-in, and srt puts in the token on the way to Claude, see D-013
            settings["network"]["tlsTerminate"] = {"excludeDomains": [host for host in opaque if host != CLAUDE_HOST]}
            # As a file and not as a variable: the environment of srt itself can be read from inside, in /proc.
            settings["credentials"] = {"files": [{
                "path": str(self.config.claude_token_file), "mode": "mask", "injectHosts": [CLAUDE_HOST],
                "extract": r"^\s*(\S+)", "onExtractNoMatch": "error",
            }]}  # fmt: skip
        return settings

    def command(self, number, work, inside, with_token=True):
        """Return the command that runs a shell script text in the sandbox of a task."""
        folder, sockets = self.input(number), self.socket_folder(number)
        for path in (folder, sockets):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        kind = "worker" if with_token else "bare"
        (folder / f"{kind}.json").write_text(json.dumps(self.srt_settings(number, work, with_token)), encoding="utf-8")
        name = f"{kind}-{secrets.token_hex(4)}.sh"
        for old in folder.glob(f"{kind}-*.sh"):
            old.unlink()
        environment = {"TMPDIR": work / "tmp", "XDG_CACHE_HOME": work / "cache", "CLAUDE_CONFIG_DIR": work / "claude"}
        lines = [f"export {key}={shlex.quote(str(value))}" for key, value in environment.items()]
        if with_token:
            lines.append(f'export {TOKEN}="$(cat {shlex.quote(str(self.config.claude_token_file))})"')
        (folder / name).write_text("\n".join([*lines, inside, ""]), encoding="utf-8")
        srt = [str(program("srt")), "--settings", str(folder / f"{kind}.json"), "--", "bash", str(folder / name)]
        # Start from an empty environment, so that nothing of the user's session gets in.
        clean = [
            "/usr/bin/env",
            "-i",
            f"HOME={Path.home()}",
            f"PATH={search_path()}",
            "LANG=C.UTF-8",
            f"TMPDIR={sockets}",
        ]
        return [*clean, *srt]

    def probe(self, number, work):
        """Try the sandbox of a task from inside. Raises IsolationError when something forbidden works."""
        canary = self.state / "canary"
        value = secrets.token_hex(16)
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        canary.write_text(value, encoding="utf-8")
        token = self.config.claude_token_file  # inside, this path shows the stand-in
        private = [path.expanduser() for path in PRIVATE if path not in (CONFIG_DIR, STATE_DIR)]
        private += [path for path in CONFIG_DIR.expanduser().glob("*") if path != token]
        private += [canary, self.state / "state.db", self.state / "mirror.git", self.config.github_token_file, "/mnt/c"]
        sandbox, sockets = self.config.sandbox, str(self.socket_folder(number))
        granted = [str(path) for path in (work, *sandbox.read, *sandbox.write)]
        forbidden = next(host for host in UNUSED_HOSTS if host not in sandbox.hosts or host == UNUSED_HOSTS[-1])
        ask = {
            "work": str(work / "tmp" / "probe"), "allowed": CLAUDE_HOST, "forbidden": forbidden,
            "private": sorted({*map(str, private)}), "canaries": [str(canary)],
            "programs": [[str(WINDOWS_PROGRAM), "/c", "exit", "0"], ["systemd-run", "--user", "--wait", "true"]],
            "tops": sorted({*HIDDEN, str(Path.home()), "/var/run"}), "skip": granted,
            "token_file": str(token), "token": hashlib.sha256(read_token(token).encode()).hexdigest(),
        }  # fmt: skip
        script = self.input(number) / "probe.py"
        script.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(HERE / "probe.py", script)
        inside = f"exec python3 -I {shlex.quote(str(script))} {shlex.quote(json.dumps(ask))}"
        try:
            done = subprocess.run(
                self.command(number, work, inside), cwd=work, capture_output=True, text=True, timeout=60
            )
            found = json.loads(done.stdout.strip().splitlines()[-1])
        except subprocess.TimeoutExpired:
            raise IsolationError("隔離の検査が60秒で終わりません") from None
        except (OSError, ValueError, IndexError):
            raise IsolationError(f"隔離の中でプログラムを動かせません: {done.stderr.strip()[-300:]}") from None
        problems = [
            text
            for wrong, text in (
                (not found["work"], "作業領域に書けない"),
                (not found["allowed"], f"{CLAUDE_HOST}につながらない"),
                (found["read"], f"読めてしまう: {'、'.join(found['read'])}"),
                (canary.read_text(encoding="utf-8") != value, "作業領域の外に書けてしまう"),
                (found["programs"], f"起動できてしまう: {'、'.join(found['programs'])}"),
                (found["proxy"] or found["direct"], "許可していない通信先につながってしまう"),
                (
                    [path for path in found["sockets"] if not path.startswith(sockets + "/")],
                    "ほかのプログラムのソケットにつながってしまう",
                ),
                (found["token"], f"Claudeのトークンの本物の値が見えてしまう: {'、'.join(found['token'])}"),
            )
            if wrong
        ]
        if problems:
            raise IsolationError(f"隔離が働いていません: {'。'.join(problems)}")

    def claude(self, prompt, *args):
        """Return the shell command that starts Claude Code with the prompt in a file."""
        words = [str(program("claude").resolve()), "--setting-sources", "project", "--permission-mode", "auto",
                 "--permission-prompts", "none", "--output-format", "stream-json", "--verbose", *args]  # fmt: skip
        return f'exec {shlex.join(words)} -p "$(cat {shlex.quote(str(prompt))})" < /dev/null'

    def launch(self, run, work, session=None):
        """Start the Worker of a run as a systemd unit, and return at once. With a session, go on with that one."""
        folder = self.input(run.issue)
        go_on = ("--resume", session) if session else ()
        claude = self.claude(folder / "prompt.txt", *go_on, "--json-schema", json.dumps(REPORT_SCHEMA))
        inside = f"cd {shlex.quote(str(work / 'repo'))} && {fetch_news(folder / NEWS)}\n{claude}"
        self._start(self.logs(run), run.issue, self.command(run.issue, work, inside), work)

    def launch_check(self, run, work, place, check, again=False):
        """Start one verification command, with the same limits as a Worker but without any credentials."""
        inside = f"cd {shlex.quote(str(work / 'repo'))} && exec bash -c {shlex.quote(check.command)} 2>&1 < /dev/null"
        self._start(
            self.check_logs(run, place, check, again),
            run.issue,
            self.command(run.issue, work, inside, with_token=False),
            work,
        )

    def inside(self, number, work, text):
        """Run a short shell command in the sandbox. Return its output, or None when it fails."""
        command = self.command(number, work, f"set -o pipefail; {text}", with_token=False)
        try:
            done = subprocess.run(command, cwd=work, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            return None
        return None if done.returncode else done.stdout

    def _start(self, logs, number, command, work):
        logs.mkdir(mode=0o700, parents=True, exist_ok=True)
        started = logs / "unit.txt"  # systemd makes it when the unit starts
        started.unlink(missing_ok=True)
        limits = self.config.limits
        properties = {
            "WorkingDirectory": work, "RuntimeMaxSec": limits.task_minutes * 60, "TimeoutStopSec": STOP_SECONDS,
            "MemoryMax": f"{limits.memory_gb}G", "MemorySwapMax": 0, "OOMPolicy": "stop",
            "StandardOutput": "null", "StandardError": f"file:{started}",
            "ExecStopPost": f'/bin/sh "{HERE / "end.sh"}" "{logs / "end"}"',
        }  # fmt: skip
        words = ["systemd-run", "--user", "--quiet", "--collect", f"--unit={self.unit(number)}"]
        words += [f"--property={name}={value}" for name, value in properties.items()]
        # -I: the working folder belongs to the Worker, so Python must not load modules from it.
        words += [sys.executable, "-I", str(HERE / "record.py"), str(logs), json.dumps(self.config.secret_rules)]
        for left in reversed(range(SYSTEMD_TRIES)):
            done = subprocess.run([*words, *command], capture_output=True, text=True, timeout=60)
            if not done.returncode:
                return
            if left:
                time.sleep(SYSTEMD_PAUSE)
            if started.exists():  # it did start, and only the answer was lost. A second Worker must not follow.
                return
        raise OSError(f"systemdで起動できません: {done.stderr.strip()[-300:]}")

    def stop(self, number):
        """Ask systemd to stop a Worker. It gets 30 seconds, then all of its programs are killed."""
        systemctl("stop", "--no-block", self.unit(number))

    def running(self, number):
        done = systemctl("show", "--property=ActiveState", "--value", self.unit(number))
        if done.returncode:
            raise OSError(f"systemdに尋ねられません: {done.stderr.strip()[-300:]}")
        return done.stdout.strip() not in ("inactive", "failed")

    def poll(self, run):
        """Return the Outcome of a run, or None while it is running."""
        if self.running(run.issue):
            return None
        end = read_end(self.logs(run))
        if not end:
            return Outcome(Kind.LOST, "結果を残さずに消えた")
        outcome = read_outcome(end, self.logs(run) / "output", self.config.limits)
        outcome.result["skills"] = guides.given(self.input(run.issue))
        return outcome

    def check(self, run, place, check, again=False):
        """Return the Check of a verification command that has ended, or None when there is no result."""
        logs = self.check_logs(run, place, check, again)
        end = read_end(logs)
        if not end:
            return None
        if end.result != "success":
            why = {"timeout": Check.TIME, "oom-kill": Check.MEMORY}.get(end.result, f"終了コード{end.status}")
            return Check(check.name, Check.FAILED, why)
        if check.not_run:
            with open(logs / "output", encoding="utf-8", errors="replace") as lines:
                if any(check.not_run in line for line in lines):
                    return Check(check.name, Check.SKIPPED, f"出力に`{check.not_run}`がある")
        return Check(check.name, Check.PASSED)


def read_end(logs):
    path = logs / "end"
    try:
        return End(*path.read_text(encoding="utf-8").split(), at=datetime.fromtimestamp(path.stat().st_mtime, UTC))
    except (OSError, TypeError):
        return None


def valid_report(report):
    if not isinstance(report, dict) or report.get("outcome") not in ("done", "needs_decision", "failed"):
        return False
    pull = report.get("pull_request")
    if pull is not None and not (
        isinstance(pull, dict) and isinstance(pull.get("title"), str) and isinstance(pull.get("body"), str)
    ):
        return False
    found = report.get("follow_ups")
    if not isinstance(found, list) or not all(
        isinstance(item, dict) and all(isinstance(item.get(name), str) for name in ("type", "title", "body"))
        for item in found
    ):
        return False
    lists = all(isinstance(report.get(name), list) for name in ("questions", "unverified"))
    return isinstance(report.get("summary"), str) and lists


def read_events(path):
    """Yield the JSON lines of an output file, one at a time because the file can be large."""
    with open(path, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield event


def told_at(event: dict[str, Any], ended: datetime) -> str:
    """Return when Claude Code wrote an event, or the end of the Worker when the event does not say it."""
    try:
        at = datetime.fromisoformat(event["written_at"])
    except (KeyError, TypeError, ValueError):
        at = ended
    return (at if at.tzinfo else ended).astimezone(UTC).isoformat()


def read_usage(event: dict[str, Any], ended: datetime) -> dict[str, Told]:
    windows = (event.get("rate_limit_info") or {}).get("unifiedWindows") or {}
    return {
        name: Told(
            name,
            {"percent": windows[key]["utilization"] * 100, "resets_at": windows[key]["resetsAt"]},
            told_at(event, ended),
        )
        for key, name in (("five_hour", FIVE_HOURS), ("seven_day", WEEK))
        if isinstance(windows.get(key), dict)
        and all(isinstance(windows[key].get(part), (int, float)) for part in ("utilization", "resetsAt"))
    }


def read_outcome(end, output, limits):  # noqa: C901  # one branch for each way in which a Worker ends
    """Turn the end of a unit and its output into the next step. Does not trust the output to be complete."""
    last, usage, session, until = {}, {}, None, None
    if output.exists():
        for event in read_events(output):
            session = event.get("session_id") or session
            if event.get("type") == "rate_limit_event":
                usage |= read_usage(event, end.at)
                info = event.get("rate_limit_info") or {}
                until = info.get("resetsAt") if info.get("status") == "rejected" else None
            elif event.get("type") == "result":
                last = event
    report = last.get("structured_output")
    kept = {"report": report, "seconds": last.get("duration_ms") and last["duration_ms"] / 1000,
            "tokens": last.get("usage"), "dollars": last.get("total_cost_usd"),
            "denied": len(last.get("permission_denials") or []), "session": session}  # fmt: skip

    def outcome(kind, reason="", until=None):
        return Outcome(kind, reason, kept, tuple(usage.values()), until, told_at(last, end.at))

    if end.result == "timeout":
        return outcome(Kind.TIME, f"{limits.task_minutes}分")
    if end.result == "oom-kill":
        return outcome(Kind.MEMORY, f"{limits.memory_gb} GB")
    if last.get("is_error") or end.result != "success" or not last:
        text = f"Claude Codeのエラー: {str(last.get('result') or end.result)[:300]}"
        error, status = last.get("api_error_type"), last.get("api_error_status")
        if error == "rate_limit_error" or status == 429:
            return outcome(Kind.LIMIT, text, until)
        if error in AUTH_ERRORS or status in (401, 403):
            return outcome(Kind.AUTH, text)
        if error in TRANSIENT_ERRORS or (isinstance(status, int) and status >= 500):
            return outcome(Kind.TRANSIENT, text)
        return outcome(Kind.OTHER, text)
    if not valid_report(report):
        return outcome(Kind.OTHER, "報告の形式が違う")
    if report["outcome"] == "needs_decision":
        return outcome(Kind.QUESTION, "\n".join(map(str, report["questions"])) or report["summary"])
    if report["outcome"] == "failed":
        return outcome(Kind.REPORTED, report["summary"])
    return outcome(None)
