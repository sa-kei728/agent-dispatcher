"""A home folder with a configuration, and the command line running in it."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fake_github import REPOSITORY, TOKEN, FakeGitHub

from agent_dispatcher import cli, config
from agent_dispatcher.shared import Shared, Told
from agent_dispatcher.store import Store

CONFIG = f"""
repository = "{REPOSITORY}"
approvers = ["boss"]
"""


class CommandTest(unittest.TestCase):
    config = CONFIG

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.github = FakeGitHub()
        self.addCleanup(self.github.close)
        patch = mock.patch.dict(os.environ, HOME=str(self.home), AGENT_DISPATCHER_API=self.github.url)
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = self.home / ".config/agent-dispatcher"
        self.state = self.home / ".local/state/agent-dispatcher" / REPOSITORY.replace("/", "--")
        self.folder.mkdir(parents=True, mode=0o700)
        self.write_config(self.config)
        self.write_config("memory_gb = 1024\n", "common")  # so that no test depends on the memory of the PC
        self.write_token("github-token", TOKEN)

    def write_config(self, text, name="target"):
        (self.folder / f"{name}.toml").write_text(text, encoding="utf-8")

    def write_token(self, name, token, mode=0o600):
        (self.folder / name).write_text(token, encoding="utf-8")
        (self.folder / name).chmod(mode)

    def command(self, *args):
        """Return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def store(self):
        store = Store(self.state / "state.db")
        self.addCleanup(store.close)
        return store

    def shared(self, name: str = "target") -> Shared:
        """Return the shared record, as the Dispatcher with this configuration uses it."""
        loaded = config.load(self.folder / f"{name}.toml")
        store = Store(loaded.state_dir / "state.db")
        self.addCleanup(store.close)
        return Shared(loaded, store)

    def tell(
        self, window: str, percent: float, resets_at: float, at: datetime | None = None, name: str = "target"
    ) -> None:
        """Record a usage, like a Dispatcher at the end of a Worker."""
        shared = self.shared(name)
        shared.keep([Told(window, {"percent": percent, "resets_at": resets_at}, (at or datetime.now(UTC)).isoformat())])
        shared.send()

    def plan(self):
        """Return (numbers that start, {number: reason})."""
        code, out, err = self.command("plan", "--json")
        self.assertEqual((code, err), (0, ""))
        answer = json.loads(out)
        return [issue["number"] for issue in answer["start"]], {i["number"]: i["reason"] for i in answer["refused"]}


TOOLS = ("srt", "bwrap", "socat", "rg", "systemd-run")
MISSING = [name for name in TOOLS if not shutil.which(name, path=f"{os.environ['PATH']}:{Path.home() / '.local/bin'}")]


@unittest.skipIf(MISSING and "REQUIRE_SANDBOX" not in os.environ, f"not installed: {MISSING}")
class SandboxTest(CommandTest):
    """Uses the real srt and systemd, a git repository on this computer, and a fake Claude Code."""

    config = CONFIG + "[limits]\nworkers = 3\nstarts_per_day = 20\n"
    claude_token = "sk-ant-oat01-fake-token-for-tests"

    def setUp(self):
        tools = Path.home() / ".local/bin"  # before the test gets its own home
        super().setUp()
        self.bin = self.home / "bin"
        self.bin.mkdir()
        shutil.copy(Path(__file__).with_name("fake_claude.py"), self.bin / "claude")
        (self.bin / "claude").chmod(0o755)
        self.behaviour()
        self.origin = self.home / "origin"
        self.make_origin()
        path = f"{self.bin}:{os.environ['PATH']}:{tools}"
        patch = mock.patch.dict(os.environ, PATH=path, AGENT_DISPATCHER_GIT=str(self.origin))
        patch.start()
        self.addCleanup(patch.stop)
        self.write_token("claude-token", self.claude_token)
        self.addCleanup(self.stop_units)
        self.github.origin = self.origin

    def git(self, *args, cwd=None):
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args]
        return subprocess.run(command, cwd=cwd or self.origin, check=True, capture_output=True, text=True).stdout

    def make_origin(self):
        self.origin.mkdir()
        self.git("init", "--quiet", "--initial-branch=main")
        (self.origin / "a.txt").write_text("a\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "--quiet", "--message=a")

    def behaviour(self, issues=None, **settings):
        """Say what the fake Claude Code does: {issue number: {...}}."""
        text = json.dumps({str(number): todo for number, todo in (issues or {}).items()} | settings)
        (self.bin / "behaviour.json").write_text(text, encoding="utf-8")

    def unit(self, number):
        return f"agent-dispatcher-{REPOSITORY.replace('/', '--')}-issue-{number}.service"

    def stop_units(self):
        subprocess.run(["systemctl", "--user", "stop", self.unit("*")], capture_output=True)

    def is_active(self, number):
        done = subprocess.run(["systemctl", "--user", "is-active", self.unit(number)], capture_output=True, text=True)
        return done.stdout.strip() in ("active", "activating", "deactivating")

    def let_end(self, number):
        """End a Worker with the behaviour "wait". Unlike a fixed time, this is right on a slow computer too."""
        (self.state / "work" / str(number) / "claude/go").touch()

    def wait_for(self, condition, seconds=40, process=None):
        """Wait for a condition. When a process ends or the time is over before it holds, fail with what the process printed."""
        deadline = time.monotonic() + seconds
        while not condition():
            ended = process and process.poll() is not None
            if ended or time.monotonic() > deadline:
                if process:
                    process.kill()
                printed = process.communicate()[0] if process else ""
                self.fail(f"{'the process ended' if ended else 'waited too long'}: {self.tasks()}\n{printed}")
            time.sleep(0.1)

    def once(self):
        code, _, err = self.command("run", "--once")
        self.assertEqual(code, 0, err)
        return err

    def work_until_ended(self, *numbers):
        """Start what may start, wait for the Workers, and collect their results."""
        self.once()
        self.wait_for(lambda: not any(self.is_active(number) for number in numbers))
        self.command("pause")
        self.once()
        self.command("resume")

    def until(self, number, *states, seconds=40):
        """Repeat single rounds until a task has one of the states. Return the task."""
        deadline = time.monotonic() + seconds
        while (task := self.tasks().get(number, {"state": None}))["state"] not in states:
            self.assertLess(time.monotonic(), deadline, task)
            self.once()
            time.sleep(0.2)
        return task

    def tasks(self):
        code, out, err = self.command("status", "--json")
        self.assertEqual(code, 0, err)
        return {task["number"]: task for task in json.loads(out)["tasks"]}

    def output(self, number, kind, subtype=None):
        """Return the last event of a kind in the logs of an issue."""
        code, out, err = self.command("logs", str(number))
        self.assertEqual(code, 0, err)
        events = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
        return [event for event in events if event["type"] == kind and subtype in (None, event.get("subtype"))][-1]

    def calls(self, number):
        path = self.state / "work" / str(number) / "claude/calls"
        return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
