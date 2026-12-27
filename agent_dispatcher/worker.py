"""Run a Worker in its sandbox, as a systemd unit that outlives the Dispatcher, and read what it reported."""

import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from agent_dispatcher.config import CONFIG_DIR, PRIVATE, STATE_DIR, ConfigError, read_token
from agent_dispatcher.store import State

HERE = Path(__file__).resolve().parent
CLAUDE_HOST = "api.anthropic.com"
FORBIDDEN_HOST = "example.com"
TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
HIDDEN = ("/home", "/mnt", "/root", "/run", "/tmp")  # all places of Unix sockets, see D-012
MINIMUM = {"claude": (2, 1, 358), "srt": (0, 0, 84)}
WINDOWS_PROGRAM = Path("/mnt/c/Windows/System32/cmd.exe")
STOP_SECONDS = 30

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
    follow_ups={"type": "array", "items": record_schema(type={"enum": ["Bug", "Feature", "Task"]}, title=TEXT, body=TEXT)},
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
- ghとpushは使えない。PRの題名と本文はpull_requestに、対象外で見つけた課題はfollow_upsに、確かめていないことと理由はunverifiedに書く。
"""


class IsolationError(Exception):
    """The sandbox does not hold. No Worker may start."""


@dataclass(frozen=True)
class End:
    """How the unit ended, as systemd saw it."""

    result: str
    code: str
    status: str


@dataclass(frozen=True)
class Outcome:
    state: State
    reason: str
    result: dict = field(default_factory=dict)  # what to keep about the run
    usage: dict = field(default_factory=dict)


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
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=60)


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
        clean = ["/usr/bin/env", "-i", f"HOME={Path.home()}", f"PATH={search_path()}", "LANG=C.UTF-8", f"TMPDIR={sockets}"]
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
        ask = {
            "work": str(work / "tmp" / "probe"), "allowed": CLAUDE_HOST, "forbidden": FORBIDDEN_HOST,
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
            done = subprocess.run(self.command(number, work, inside), cwd=work, capture_output=True, text=True, timeout=60)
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
                ([path for path in found["sockets"] if not path.startswith(sockets + "/")], "ほかのプログラムのソケットにつながってしまう"),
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

    def launch(self, run, work):
        """Start the Worker of a run as a systemd unit, and return at once."""
        logs, folder, limits = self.logs(run), self.input(run.issue), self.config.limits
        logs.mkdir(mode=0o700, parents=True, exist_ok=True)
        claude = self.claude(folder / "prompt.txt", "--json-schema", json.dumps(REPORT_SCHEMA))
        inside = f"cd {shlex.quote(str(work / 'repo'))} && {claude}"
        properties = {
            "WorkingDirectory": work, "RuntimeMaxSec": limits.task_minutes * 60, "TimeoutStopSec": STOP_SECONDS,
            "MemoryMax": f"{limits.memory_gb}G", "MemorySwapMax": 0, "OOMPolicy": "stop",
            "StandardOutput": f"file:{logs / 'output.jsonl'}", "StandardError": f"file:{logs / 'error.txt'}",
            "ExecStopPost": f'/bin/sh "{HERE / "end.sh"}" "{logs / "end"}"',
        }  # fmt: skip
        self._start(self.unit(run.issue), properties, self.command(run.issue, work, inside))

    def _start(self, unit, properties, command):
        words = ["systemd-run", "--user", "--quiet", "--collect", f"--unit={unit}"]
        words += [f"--property={name}={value}" for name, value in properties.items()]
        done = subprocess.run([*words, *command], capture_output=True, text=True, timeout=60)
        if done.returncode:
            raise OSError(f"Workerを起動できません: {done.stderr.strip()[-300:]}")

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
        try:
            result, code, status = (self.logs(run) / "end").read_text(encoding="utf-8").split()
        except (OSError, ValueError):
            return Outcome(State.UNKNOWN, "結果を残さずに消えた。作業領域とログを確かめる")
        return read_outcome(End(result, code, status), self.logs(run) / "output.jsonl", self.config.limits)


def valid_report(report):
    if not isinstance(report, dict) or report.get("outcome") not in ("done", "needs_decision", "failed"):
        return False
    return isinstance(report.get("summary"), str) and isinstance(report.get("questions"), list)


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


def read_usage(event):
    windows = (event.get("rate_limit_info") or {}).get("unifiedWindows") or {}
    return {
        name: {"percent": windows[key]["utilization"] * 100, "resets_at": windows[key]["resetsAt"]}
        for key, name in (("five_hour", "5時間枠"), ("seven_day", "週の枠"))
        if isinstance(windows.get(key), dict) and {"utilization", "resetsAt"} <= windows[key].keys()
    }


def read_outcome(end, output, limits):
    """Turn the end of a unit and its output into the next state. Does not trust the output to be complete."""
    last, usage = None, {}
    if output.exists():
        for event in read_events(output):
            if event.get("type") == "rate_limit_event":
                usage |= read_usage(event)
            elif event.get("type") == "result":
                last = event
    last = last or {}
    report = last.get("structured_output")
    kept = {"report": report, "seconds": last.get("duration_ms") and last["duration_ms"] / 1000,
            "tokens": last.get("usage"), "dollars": last.get("total_cost_usd"),
            "denied": len(last.get("permission_denials") or [])}  # fmt: skip

    def outcome(state, reason=""):
        return Outcome(state, reason, kept, usage)

    if end.result == "timeout":
        return outcome(State.FAILED, f"時間切れ({limits.task_minutes}分)")
    if end.result == "oom-kill":
        return outcome(State.FAILED, f"メモリ不足({limits.memory_gb} GB)")
    if last.get("is_error") or end.result != "success" or not last:
        return outcome(State.FAILED, f"Claude Codeのエラー: {str(last.get('result') or end.result)[:300]}")
    if not valid_report(report):
        return outcome(State.FAILED, "報告の形式が違う")
    if report["outcome"] == "needs_decision":
        return outcome(State.DECISION, " / ".join(map(str, report["questions"])) or report["summary"])
    if report["outcome"] == "failed":
        return outcome(State.FAILED, report["summary"])
    return outcome(State.VERIFYING)
