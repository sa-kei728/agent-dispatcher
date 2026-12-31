"""F06-11 to F06-17: Dispatchers with the same token file share the usage and the stops of Claude."""

import contextlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import unittest
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from fake_github import REPOSITORY, FakeGitHub
from helpers import CommandTest, SandboxTest

from agent_dispatcher import shared
from agent_dispatcher.shared import FIVE_HOURS, STOP, WEEK, Told

OTHER = f"owner/other-{os.getpid()}"
HOUR = timedelta(hours=1)
WRITER = """
import sys
from datetime import UTC, datetime, timedelta
sys.path[:0] = sys.argv[1:3]
from agent_dispatcher import config
from agent_dispatcher.shared import FIVE_HOURS, WEEK, Shared, Told
from agent_dispatcher.store import Store
loaded = config.load(sys.argv[3])
record, first, base = Shared(loaded, Store(loaded.state_dir / "state.db")), int(sys.argv[4]), datetime.fromisoformat(sys.argv[5])
record.store.db.execute("PRAGMA synchronous = OFF")  # so that most of the time goes to the shared file, where the two meet
print("ready", flush=True)
sys.stdin.readline()
failed = 0
for step in range(first, 200, 2):
    for window, place in ((FIVE_HOURS, step), (WEEK, 199 - step)):  # one gets newer with each write, and the other gets older
        record.keep([Told(window, {"percent": place, "resets_at": 0}, (base + timedelta(seconds=place)).isoformat())])
    record.send()
    failed += record.store.fact("unshared") is not None
print(failed)
"""


class TwoDispatchers(CommandTest):
    """A second Dispatcher with the configuration "other", for another repository and with the same token file."""

    def setUp(self) -> None:
        super().setUp()
        self.now = datetime.now(UTC)
        self.reset = int((self.now + HOUR).timestamp())
        self.other_github = FakeGitHub(OTHER)
        self.addCleanup(self.other_github.close)
        self.write_other()

    def write_other(self, more: str = "", limits: str = "") -> None:
        text = self.config.replace(REPOSITORY, OTHER).replace("[limits]\n", "")
        top, _, rest = text.partition("workers =")
        self.write_config(f"{top}{more}\n[limits]\n{limits}\n{'workers =' + rest if rest else ''}", "other")

    @contextlib.contextmanager
    def on(self, name: str) -> Iterator[None]:
        """Let every command of the block use one of the two."""
        github = {"target": self.github, "other": self.other_github}[name]
        real = self.command
        with (
            mock.patch.dict(os.environ, AGENT_DISPATCHER_API=github.url),
            mock.patch.object(self, "command", lambda *args: real("--config", name, *args)),
        ):
            yield

    def status(self, name: str) -> dict[str, Any]:
        with self.on(name):
            code, out, err = self.command("status", "--json")
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)

    def percents(self, name: str) -> dict[str, float]:
        return {window: used["percent"] for window, used in self.status(name)["usage"].items()}

    def stop(self, at: datetime, name: str = "target", until: int | None = None) -> None:
        record = self.shared(name)
        record.keep([Told(STOP, {"reason": "認証エラー", "until": until}, at.isoformat())])
        record.send()

    def resume(self, name: str) -> tuple[int, str, str]:
        with self.on(name):
            return self.command("resume")

    def starts(self, name: str) -> list[int]:
        with self.on(name):
            return self.plan()[0]


class RecordTest(TwoDispatchers):
    def setUp(self) -> None:
        super().setUp()
        self.github.add(1)
        self.other_github.add(2)

    def test_f06_12_the_newer_time_stays(self) -> None:
        for first, second in ((("target", 40, 2), ("other", 30, 1)), (("target", 30, 1), ("other", 40, 2))):
            with self.subTest(first=first):
                self.shared().path.unlink(missing_ok=True)
                for name, percent, minute in (first, second):
                    self.tell(FIVE_HOURS, percent, self.reset, self.now - HOUR + timedelta(minutes=minute), name)
                self.assertEqual(
                    (self.percents("target"), self.percents("other")), ({FIVE_HOURS: 40}, {FIVE_HOURS: 40})
                )

    def test_f06_12_each_window_has_its_own_time(self) -> None:
        self.tell(FIVE_HOURS, 40, self.reset, self.now - HOUR)
        self.tell(WEEK, 50, self.reset, self.now - 2 * HOUR, "other")
        self.assertEqual(self.percents("target"), {FIVE_HOURS: 40, WEEK: 50})

    def test_f06_12_a_time_in_the_future(self) -> None:
        self.tell(FIVE_HOURS, 99, self.reset, self.now + 24 * HOUR)
        self.assertLess(
            datetime.fromisoformat(self.status("other")["usage"][FIVE_HOURS]["recorded_at"]), datetime.now(UTC)
        )
        self.tell(FIVE_HOURS, 10, self.reset, name="other")
        self.assertEqual(self.percents("target"), {FIVE_HOURS: 10})
        # The clock was wrong when a value was written, and is right again.
        with contextlib.closing(sqlite3.connect(self.shared().path, isolation_level=None)) as db:
            db.execute("UPDATE latest SET recorded_at = ?", ((self.now + 24 * HOUR).isoformat(),))
        self.tell(FIVE_HOURS, 20, self.reset)
        self.assertEqual(self.percents("target"), {FIVE_HOURS: 20})

    def test_f06_13_resume_forgets_the_usage_for_all(self) -> None:
        for window in (FIVE_HOURS, WEEK):
            self.tell(window, 95, self.reset)
        self.assertEqual((self.starts("target"), self.starts("other")), ([], []))
        with self.on("target"):
            self.command("pause")
        self.assertEqual(self.resume("other")[0], 0)
        self.assertEqual((self.starts("target"), self.starts("other")), ([], [2]))
        self.assertTrue(self.status("target")["paused"])
        self.tell(
            FIVE_HOURS, 96, self.reset, self.now
        )  # of a Worker that ended before, and whose Dispatcher writes it now
        self.assertEqual(self.percents("other"), {})
        self.tell(FIVE_HOURS, 97, self.reset)
        self.assertEqual(self.starts("other"), [])

    def test_f06_13_resume_of_a_pause_keeps_the_usage(self) -> None:
        self.tell(FIVE_HOURS, 95, self.reset)
        with self.on("other"):
            self.command("pause")
        self.resume("other")
        self.assertEqual((self.starts("target"), self.starts("other")), ([], []))
        self.resume("other")
        self.assertEqual((self.starts("target"), self.starts("other")), ([1], [2]))

    def test_f06_14_resume_ends_a_stop_for_all(self) -> None:
        self.stop(datetime.now(UTC))
        self.assertEqual((self.starts("target"), self.starts("other")), ([], []))
        with self.on("other"):
            self.assertIn("認証エラー(`resume`するまで)", self.command("plan")[1])
        self.resume("other")
        self.assertEqual((self.starts("target"), self.starts("other")), ([1], [2]))
        self.stop(self.now)  # older than the resume, and written later
        self.assertEqual((self.starts("target"), self.starts("other")), ([1], [2]))

    def test_f06_15_other_token_files(self) -> None:
        self.write_token("second-token", "second-value")
        self.write_token("claude-token", "first-value")
        self.write_other(f'claude_token_file = "{self.folder}/second-token"')
        self.tell(FIVE_HOURS, 95, self.reset)
        self.stop(datetime.now(UTC))
        self.assertEqual((self.starts("target"), self.starts("other")), ([], [2]))
        self.resume("other")
        self.assertEqual((self.starts("target"), self.percents("target")), ([], {FIVE_HOURS: 95}))
        (self.folder / "link").symlink_to("claude-token")
        self.write_other('claude_token_file = "~/.config/agent-dispatcher/link"')
        self.assertEqual((self.starts("other"), self.percents("other")), ([], {FIVE_HOURS: 95}))
        content = self.shared().path.read_bytes()
        self.assertEqual(
            [value in content for value in (b"first-value", b"second-value", b"claude-token")], [False, False, True]
        )
        self.assertEqual(self.shared().path.stat().st_mode & 0o777, 0o600)

    def test_f06_16_without_a_record(self) -> None:
        self.assertFalse(self.shared().path.exists())
        self.assertEqual((self.starts("other"), self.status("other")["shared_problem"]), ([2], None))
        self.assertFalse(self.shared().path.exists())  # looking makes no file
        self.shared().path.touch()  # a crash before the first value
        self.assertEqual(self.starts("other"), [2])
        self.tell(FIVE_HOURS, 95, self.reset)
        self.assertEqual(self.starts("other"), [])

    def assert_unusable(self, reason: str, how: str) -> None:
        """No new Worker, the reason and the repair in both commands, and no effect of resume."""
        self.assertEqual(self.starts("other"), [])
        with self.on("other"):
            self.command("pause")
            for command in ("status", "plan"):
                code, out, _ = self.command(command)
                self.assertEqual(code, 0)
                for part in (reason, how, str(self.shared().path)):
                    self.assertIn(part, out)
            code, out, err = self.command("resume")
            self.assertEqual((code, out, reason in err), (1, "", True))
        self.assertTrue(self.status("other")["paused"])

    def test_f06_16_broken_or_of_another_version(self) -> None:
        def newer(path: Path) -> None:
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("PRAGMA user_version = 99")

        def without_table(path: Path) -> None:
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("DROP TABLE latest")

        def strange_value(path: Path) -> None:
            with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
                db.execute("UPDATE latest SET value = '{'")

        path = self.shared().path
        cases = (
            (lambda path: path.write_bytes(b"not a database" * 100), "file is not a database", "別の場所に移す"),
            (newer, f"形式は99で、このバージョンが対応する形式は{shared.FORMAT}", "同じ新しいバージョンに更新する"),
            (without_table, "no such table", "別の場所に移す"),
            (strange_value, "Expecting", "別の場所に移す"),
            (lambda path: (path.unlink(), path.mkdir()), "unable to open database file", "権限"),
        )
        for damage, reason, how in cases:
            with self.subTest(reason):
                self.tell(FIVE_HOURS, 10, self.reset)
                damage(path)
                if reason == "Expecting":  # only reading meets it, so a resume repairs the record
                    self.assertIn(how, self.status("other")["shared_problem"])
                    self.assertEqual(self.starts("other"), [])
                else:
                    self.assert_unusable(reason, how)
                path.rmdir() if path.is_dir() else path.unlink()
                self.resume("other")
                self.assertEqual(self.starts("other"), [2])
                path.unlink()

    def test_f06_16_locked(self) -> None:
        self.tell(FIVE_HOURS, 10, self.reset)
        with contextlib.closing(sqlite3.connect(self.shared().path, isolation_level=None)) as db:
            db.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            self.assertIn("database is locked", self.status("other")["shared_problem"])
            self.assertGreaterEqual(time.monotonic() - started, 5)
            with mock.patch.object(shared, "WAIT_SECONDS", 0.1):
                self.assert_unusable("database is locked", "終わらせる")
        self.resume("other")
        self.assertEqual(self.starts("other"), [2])

    def test_f06_17_two_writers(self) -> None:
        root, base = Path(__file__).resolve().parent, self.now - HOUR
        arguments = [sys.executable, "-c", WRITER, str(root.parent), str(root)]
        writers = [
            subprocess.Popen([*arguments, str(self.folder / f"{name}.toml"), str(first), base.isoformat()], text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for first, name in enumerate(("target", "other"))
        ]  # fmt: skip
        for writer in writers:
            self.assertEqual(writer.stdout.readline(), "ready\n")
        for writer in writers:
            writer.stdin.write("\n")
            writer.stdin.flush()
        self.assertEqual([writer.communicate()[:2] for writer in writers], [("0\n", "")] * 2)
        self.assertEqual(self.percents("target"), {FIVE_HOURS: 199, WEEK: 199})
        with contextlib.closing(sqlite3.connect(self.shared().path)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_f06_18_the_format_before(self) -> None:
        self.tell(FIVE_HOURS, 42, self.reset)
        self.stop(self.now)
        path = self.shared().path
        copy = path.with_name(f"{path.name}.format-1")
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.executescript("DROP TABLE memory; PRAGMA user_version = 1;")
        before = path.read_bytes()
        with self.on("other"):
            self.assertEqual(json.loads(self.command("plan", "--json")[1])["stop"]["reason"], "認証エラー")
        self.assertEqual(
            (self.percents("other"), self.status("other")["hold"]["reason"]), ({FIVE_HOURS: 42}, "認証エラー")
        )
        self.assertEqual((path.read_bytes(), copy.exists()), (before, False))
        self.tell(WEEK, 7, self.reset, name="other")
        self.assertEqual(self.percents("target"), {FIVE_HOURS: 42, WEEK: 7})
        self.assertEqual(self.status("target")["hold"]["reason"], "認証エラー")
        for file, number in ((path, shared.FORMAT), (copy, 1)):
            with contextlib.closing(sqlite3.connect(file)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (number,))
                self.assertGreaterEqual(db.execute("SELECT count(*) FROM latest").fetchone()[0], 2)

    def test_f06_17_the_time_and_the_repository_are_shown(self) -> None:
        early, late = self.now - 5 * HOUR, self.now - 3 * HOUR
        self.tell(FIVE_HOURS, 41, self.reset, early)
        self.tell(WEEK, 42, self.reset, late, "other")
        self.stop(late)
        entries = {
            FIVE_HOURS: {
                "percent": 41,
                "resets_at": self.reset,
                "recorded_at": early.isoformat(),
                "recorded_by": REPOSITORY,
            },
            WEEK: {"percent": 42, "resets_at": self.reset, "recorded_at": late.isoformat(), "recorded_by": OTHER},
        }
        stop = {"reason": "認証エラー", "until": None, "recorded_at": late.isoformat(), "recorded_by": REPOSITORY}
        status = self.status("other")
        self.assertEqual((status["usage"], status["hold"]), (entries, stop))
        with self.on("other"):
            plan = json.loads(self.command("plan", "--json")[1])
            self.assertEqual((plan["usage"], plan["stop"]), (entries, stop))
            for command in ("status", "plan"):
                out = self.command(command)[1]
                shown = (
                    (f"{FIVE_HOURS}: 41%", early, REPOSITORY),
                    (f"{WEEK}: 42%", late, OTHER),
                    ("認証エラー(", late, REPOSITORY),
                )
                for start, at, by in shown:
                    self.assertRegex(out, rf"{re.escape(start)}.*{at.astimezone():%m-%d %H:%M}に{by}が記録")


class WorkerTest(TwoDispatchers, SandboxTest):
    """The same with real rounds and Workers."""

    def setUp(self) -> None:
        super().setUp()
        self.other_github.origin = self.origin
        units = f"agent-dispatcher-{OTHER.replace('/', '--')}-issue-*.service"
        self.addCleanup(lambda: subprocess.run(["systemctl", "--user", "stop", units], capture_output=True))

    def test_f06_11_the_usage_that_another_dispatcher_learned(self) -> None:
        number = 0
        for window, name, limit in (
            ("five_hour", FIVE_HOURS, "stop_at_5h_percent"),
            ("seven_day", WEEK, "stop_at_week_percent"),
        ):
            with self.subTest(name):
                number += 1
                self.shared().path.unlink(missing_ok=True)
                self.other_github.issues.clear()
                usage = {window: {"utilization": 0.95, "resetsAt": self.reset}}
                self.behaviour({number: {"usage": usage}, number + 10: {"wait": True}})
                self.github.add(number)
                self.until(number, "レビュー待ち")
                self.other_github.add(number + 10)
                self.write_other(limits=f"{limit} = 90")
                with self.on("other"):
                    self.once()
                    self.assertNotIn(number + 10, self.tasks())
                    self.assertIn(f"{name}を95%使った(上限90%)", self.command("plan")[1])
                self.write_other(limits=f"{limit} = 96")
                self.assertEqual(self.starts("other"), [number + 10])
                self.write_other(limits=f"{limit} = 90")
                self.assertEqual(self.starts("other"), [])
                self.github.add(number + 20)
                self.assertEqual(self.starts("target"), [])
                self.reach_the_reset()
                self.assertEqual(self.starts("target"), [number + 20])
                self.github.issues.pop(number + 20)
                with self.on("other"):
                    self.once()
                    self.assertIn(number + 10, self.tasks())

    def test_f06_12_the_time_comes_from_the_output(self) -> None:
        old = self.now - HOUR
        usage = {"usage": {"five_hour": {"utilization": 0.5, "resetsAt": self.reset}}}
        self.behaviour(
            {
                1: usage | {"written_at": old.isoformat().replace("+00:00", "Z")},
                2: usage,
                3: usage | {"written_at": "?"},
            }
        )
        self.github.add(1)
        self.until(1, "レビュー待ち")
        self.assertEqual(self.status("other")["usage"][FIVE_HOURS]["recorded_at"], old.isoformat())
        for number in (2, 3):
            self.github.add(number)
            self.once()
            self.wait_for(lambda number=number: not self.is_active(number))
            ended = datetime.now(UTC)
            time.sleep(1)  # the Dispatcher looks later
            self.once()
            at = datetime.fromisoformat(self.status("other")["usage"][FIVE_HOURS]["recorded_at"])
            self.assertTrue(timedelta(0) <= ended - at < timedelta(seconds=5), (at, ended))

    def test_f06_14_a_limit_with_a_known_end(self) -> None:
        self.behaviour(
            {
                1: [
                    {"error": "limit reached", "error_type": "rate_limit_error", "rejected": {"resetsAt": self.reset}},
                    {},
                ]
            }
        )
        self.github.add(1)
        self.until(1, "利用制限待ち")
        self.other_github.add(2)
        with self.on("other"):
            self.once()
            self.assertEqual(self.tasks(), {})
            self.reach_the_reset()
            self.until(2, "レビュー待ち")
        self.until(1, "レビュー待ち")

    def test_f06_14_without_a_known_end_or_login(self) -> None:
        limit, login = (
            {"error": "limit reached", "error_type": "rate_limit_error"},
            {"error": "401", "error_type": "authentication_error"},
        )
        self.behaviour({1: [limit, {}], 2: [login, {}]})
        for number, state in ((1, "利用制限待ち"), (2, "失敗")):
            with self.subTest(state):
                self.github.add(number)
                self.until(number, state)
                self.other_github.add(number + 10)
                with self.on("other"):
                    self.once()
                    self.assertNotIn(number + 10, self.tasks())
                self.assertEqual(self.resume("other")[0], 0)
                if state == "失敗":
                    self.command("--config", "target", "retry", str(number))
                self.until(number, "レビュー待ち")
                with self.on("other"):
                    self.until(number + 10, "レビュー待ち")

    def test_f06_16_a_running_worker_goes_on(self) -> None:
        usage = {"five_hour": {"utilization": 0.95, "resetsAt": self.reset}}
        self.behaviour({1: {"wait": True, "usage": usage}, 2: {}})
        self.github.add(1)
        self.once()
        path = self.shared().path
        path.write_bytes(b"not a database" * 100)
        self.github.add(2)
        self.let_end(1)
        self.assertTrue(self.until(1, "レビュー待ち")["pull"])
        self.assertNotIn(2, self.tasks())
        self.assertIn("別の場所に移す", self.command("--config", "target", "run", "--once")[2])
        path.rename(path.with_name("moved"))
        self.assertIsNotNone(self.status("target")["shared_problem"])  # the value of the Worker is not written yet
        self.once()
        self.assertIsNone(self.status("target")["shared_problem"])
        self.assertEqual(self.percents("other"), {FIVE_HOURS: 95})
        self.assertNotIn(2, self.tasks())  # the value of the Worker that ended meanwhile counts
        self.resume("target")
        self.until(2, "レビュー待ち")

    def reach_the_reset(self) -> None:
        """Move the end of the limits into the past, so that no test depends on the speed of the computer."""
        past = int(self.now.timestamp()) - 1
        with contextlib.closing(sqlite3.connect(self.shared().path, isolation_level=None)) as db:
            db.execute("UPDATE latest SET value = json_replace(value, '$.resets_at', ?1, '$.until', ?1)", (past,))
        self.store().db.execute("UPDATE task SET wake_at = ? WHERE wake_at IS NOT NULL", (self.now.isoformat(),))

    def once(self) -> str:
        return self._on_target(super().once)

    def tasks(self) -> dict[int, dict[str, Any]]:
        return self._on_target(super().tasks)

    def _on_target(self, action: Any) -> Any:
        if "command" in vars(self):  # inside of on()
            return action()
        with self.on("target"):
            return action()


if __name__ == "__main__":
    unittest.main()
