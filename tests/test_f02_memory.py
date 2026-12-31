"""F02-17 to F02-26, and F05-11 to F05-13: all Dispatchers of the PC share one limit for the memory of their tasks at work."""

import json
import os
import re
import signal
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import test_f06_shared as two
from fake_github import REPOSITORY
from helpers import CONFIG, SandboxTest

from agent_dispatcher import config, memory
from agent_dispatcher.lock import Lock

ROOT = Path(__file__).resolve().parents[1]
THIRD = "owner--third"  # a Dispatcher that does not run. Only its Workers count
FIRST = "全体のメモリの空きを、{}が先に待っている"
UNKNOWN = "使うメモリを記録していないDispatcherが動いている: {}。"


def full(limit: int, used: int) -> str:
    return f"全体のメモリの上限({limit} GB、今の合計{used} GB)"


class SharedMemoryTest(two.TwoDispatchers):
    """Two Dispatchers with real locks and the real shared file. The test sets the Workers that systemd shows, and the time."""

    def setUp(self) -> None:
        super().setUp()
        self.alive: dict[str, dict[int, int]] = {}
        self.time = datetime.now(UTC)
        clock = mock.patch.object(memory, "datetime", wraps=datetime)
        clock.start().now.side_effect = lambda zone: self.time.astimezone(zone)
        self.addCleanup(clock.stop)
        units = mock.patch.object(memory, "workers_alive", lambda: {name: dict(at) for name, at in self.alive.items()})
        units.start()
        self.addCleanup(units.stop)
        self.locks: dict[str, Lock] = {}

    def folder_of(self, name: str) -> Path:
        return self.state if name == "target" else self.state.with_name(two.OTHER.replace("/", "--"))

    def start(self, name: str) -> None:
        """Hold the lock, like a Dispatcher that runs."""
        self.locks[name] = Lock(self.folder_of(name))
        self.addCleanup(self.locks[name].file.close)
        self.assertTrue(self.locks[name].take())

    def end(self, name: str) -> None:
        self.locks[name].file.close()

    def memory(self, name: str, limit: int = 12, gb: int = 6) -> memory.Memory:
        """Start the Dispatcher of a configuration, and return its view of the memory."""
        repository = {"target": REPOSITORY, "other": two.OTHER}[name]
        self.write_config(CONFIG.replace(REPOSITORY, repository) + f"[limits]\nmemory_gb = {gb}\n", name)
        shared = self.shared(name)
        self.start(name)
        found = memory.Memory(config.load(self.folder / f"{name}.toml"), limit, shared)
        found.begin()
        return found

    def third(self, gb: int) -> None:
        """Let the Worker of a third Dispatcher use memory."""
        with Lock(self.state.with_name(THIRD)):
            self.alive[THIRD] = {9: gb}

    def test_f02_17_the_sum_stays_within_the_limit(self) -> None:
        a, b = self.memory("target"), self.memory("other")
        self.assertEqual([a.ask(1), b.ask(1)], [None, None])
        self.assertEqual([a.ask(2), b.ask(2)], [full(12, 12)] * 2)
        self.assertEqual((a.look().used, b.look().used), (12, 12))
        self.assertIsNone(a.ask(1))  # it has its memory already
        self.assertEqual(a.look().used, 12)

    def test_f02_18_only_one_gets_the_last_place(self) -> None:
        both = [self.memory("target", 6), self.memory("other", 6)]
        gate = threading.Barrier(2)

        def ask(one: memory.Memory) -> str | None:
            gate.wait()
            return one.ask(1)

        with ThreadPoolExecutor(2) as pool:
            for _ in range(25):
                answers = list(pool.map(ask, both))
                self.assertEqual(answers.count(None), 1, answers)
                self.assertEqual(both[0].look().used, 6)
                for one in both:
                    one.sync(())
                    one.leave()

    def test_f02_20_a_smaller_one_does_not_pass(self) -> None:
        self.third(6)
        a, b = self.memory("target", 8), self.memory("other", 8, 2)
        self.assertEqual(a.ask(1), full(8, 6))
        self.time += timedelta(seconds=1)
        self.assertEqual(b.ask(1), FIRST.format(REPOSITORY))
        self.assertEqual((b.look().used, b.look().first), (6, REPOSITORY))
        self.alive.clear()
        self.assertEqual(b.ask(1), FIRST.format(REPOSITORY))
        self.assertEqual([a.ask(1), b.ask(1)], [None, None])

    def test_f02_21_the_next_one_when_the_first_gives_up(self) -> None:
        def later(a: memory.Memory) -> None:
            self.time += timedelta(seconds=memory.ROUNDS * 60 + 1)  # it hangs, and does not ask any more

        for name, give_up in (
            ("ends", lambda a: self.end("target")),
            ("no task", lambda a: a.leave()),
            ("hangs", later),
        ):
            with self.subTest(name):
                self.third(6)
                a, b = self.memory("target", 8), self.memory("other", 8, 2)
                a.ask(1)
                self.time += timedelta(seconds=1)
                self.assertEqual(b.ask(1), FIRST.format(REPOSITORY))
                give_up(a)
                self.assertIsNone(b.ask(1))
                b.sync(())
                a.leave()
                self.end("target")
                self.end("other")

    def test_f02_22_a_task_larger_than_the_limit(self) -> None:
        self.third(2)
        a = self.memory("target", 4)
        self.assertEqual(a.ask(1), full(4, 2))
        self.alive.clear()
        self.assertIsNone(a.ask(1))
        self.assertEqual(a.ask(2), full(4, 6))

    def test_f02_23_the_workers_of_a_killed_dispatcher(self) -> None:
        a, b = self.memory("target"), self.memory("other")
        self.assertEqual([a.ask(1), a.ask(2)], [None, None])
        self.end("target")  # its row still says 12
        self.alive[self.state.name] = {1: 6, 2: 6}
        self.assertEqual(b.ask(3), full(12, 12))
        self.alive[self.state.name] = {1: 6}
        self.assertIsNone(b.ask(3))
        a = self.memory("target")
        self.assertEqual((a.holds(1), a.holds(2), a.look().used), (True, False, 12))
        self.assertEqual(a.ask(2, at_work=True), full(12, 12))
        b.sync(())
        self.assertIsNone(a.ask(2, at_work=True))

    def test_f02_25_a_dispatcher_that_records_nothing(self) -> None:
        a, other = self.memory("target"), self.shared("other")
        self.start("other")
        why = a.ask(1)
        self.assertIn(UNKNOWN.format(two.OTHER), why or "")
        self.assertIn("直し方: ", why or "")
        self.assertEqual((a.look().used, a.look().problem), (None, why))
        self.assertIsNone(a.ask(2, at_work=True))  # what runs already goes on
        new = memory.Memory(config.load(self.folder / "other.toml"), 12, other)
        self.assertIn("メモリの上限", new.ask(1) or "メモリの上限")  # its first question records it too
        self.assertIsNone(a.look().problem)
        new.sync(())
        new.leave()
        self.assertIsNone(a.ask(1))

    def test_f02_25_without_the_shared_file(self) -> None:
        a = self.memory("target")
        path = a.shared.path
        path.rename(path.with_name("moved"))
        path.write_bytes(b"not a database" * 100)
        self.assertIn("共有の記録を使えない", a.ask(1) or "")
        self.assertIsNone(a.ask(2, at_work=True))
        path.unlink()
        self.assertIsNone(a.ask(1))
        self.assertEqual(a.look().used, 12)  # also the one that went on meanwhile

    def test_the_workers_that_systemd_shows(self) -> None:
        shown = (
            f"Id=agent-dispatcher-owner--name-issue-3.service\nActiveState=active\nMemoryMax={6 * 1024**3}\n\n"
            f"Id=agent-dispatcher-owner--name-issue-4.service\nActiveState=failed\nMemoryMax={6 * 1024**3}\n"
        )
        mock.patch.stopall()
        with mock.patch.object(memory, "systemctl", return_value=subprocess.CompletedProcess([], 0, shown, "")):
            self.assertEqual(REAL_WORKERS_ALIVE(), {"owner--name": {3: 6}})
        with (
            mock.patch.object(memory, "systemctl", return_value=subprocess.CompletedProcess([], 1, "", "no bus")),
            self.assertRaisesRegex(memory.SharedError, "動いているWorkerのメモリを調べられない.*no bus"),
        ):
            REAL_WORKERS_ALIVE()


REAL_WORKERS_ALIVE = memory.workers_alive


class CommonFileTest(two.TwoDispatchers):
    def limit(self) -> int:
        limit: int = self.status("target")["memory"]["limit_gb"]
        return limit

    def test_f05_11_the_limit(self) -> None:
        self.write_config("memory_gb = 12\n", "common")
        self.assertEqual(self.limit(), 12)
        self.write_config("", "common")
        total = re.search(r"MemTotal: +(\d+) kB", Path("/proc/meminfo").read_text(encoding="utf-8"))
        assert total
        self.assertEqual(self.limit(), int(total[1]) // 1024**2)
        (self.folder / "common.toml").unlink()
        self.assertEqual(self.limit(), int(total[1]) // 1024**2)

    def test_f05_12_it_is_no_target(self) -> None:
        (self.folder / "other.toml").unlink()
        self.assertEqual(self.command("status", "--json")[0], 0)  # target is the only one
        for name in ("common", str(self.folder / "common.toml")):
            for command in ("status", "plan", "run"):
                code, _, err = self.command("--config", name, command)
                self.assertNotEqual(code, 0)
                self.assertIn("共通の設定ファイルなので、対象リポジトリの設定として使えません", err)

    def test_f05_13_a_wrong_value(self) -> None:
        self.write_token("claude-token", "token")
        for text, item in (
            ("memory = 3\n", "memory"),
            ("memory_gb = 0\n", "memory_gb"),
            ("memory_gb = 1025\n", "memory_gb"),
        ):
            self.write_config(text, "common")
            for command in (("run", "--once"), ("plan",), ("status",)):
                with self.subTest(text, command=command):
                    code, _, err = self.command("--config", "target", *command)
                    self.assertNotEqual(code, 0)
                    self.assertRegex(err, rf"common\.toml: .*\b{item}\b")
        self.assertFalse(self.store().records())


class RoundTest(two.TwoDispatchers, SandboxTest):
    """The same with real rounds, commands, and Workers."""

    def setUp(self) -> None:
        super().setUp()
        self.other_github.origin = self.origin
        self.other_state = self.state.with_name(two.OTHER.replace("/", "--"))
        units = f"agent-dispatcher-{two.OTHER.replace('/', '--')}-issue-*.service"
        self.addCleanup(lambda: subprocess.run(["systemctl", "--user", "stop", units], capture_output=True))
        self.write_config("memory_gb = 6\n", "common")

    def run_dispatcher(self, name: str) -> subprocess.Popen[bytes]:
        github = {"target": self.github, "other": self.other_github}[name]
        run = subprocess.Popen(
            [sys.executable, "-m", "agent_dispatcher", "--config", name, "run"], cwd=self.home, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, env=os.environ | {"PYTHONPATH": str(ROOT), "AGENT_DISPATCHER_API": github.url},
        )  # fmt: skip
        self.addCleanup(run.wait)
        self.addCleanup(run.kill)
        return run

    def state_of(self, name: str, number: int) -> str | None:
        with self.on(name):
            found: str | None = self.tasks().get(number, {"state": None})["state"]
        return found

    def test_f02_17_and_f02_19_the_next_one_starts_by_itself(self) -> None:
        quick = "check_seconds = 10\n"
        self.write_other(limits=quick, more="")
        self.write_config(self.config + quick + "[[verify]]\nname = 'long'\ncommand = 'sleep 15'\n")
        self.behaviour({1: {"wait": True}, 2: {"wait": True}})
        self.github.add(1)
        self.run_dispatcher("target")
        self.wait_for(lambda: self.calls(1))
        self.other_github.add(2)
        self.run_dispatcher("other")
        # Between its start and its first row the sum is unknown, so wait for both.
        self.wait_for(lambda: (seen := self.status("other"))["running"] and seen["memory"]["used_gb"] == 6)
        self.let_end(1)
        self.wait_for(lambda: self.state_of("target", 1) == "検証中")
        seen = self.status("other")["memory"]
        self.assertEqual(seen["used_gb"], 6, seen["problem"])
        while (other := self.state_of("other", 2)) is None and self.state_of("target", 1) != "レビュー待ち":
            pass
        if other:  # it can start between the two looks, but never before the pull request is there
            task = self.status("target")["tasks"][0]
            self.assertEqual(task["state"], "レビュー待ち", task["reason"])
        self.wait_for(lambda: self.state_of("other", 2) == "実行中", 15)

    def test_f02_23_after_a_kill(self) -> None:
        self.behaviour({1: {"wait": True}, 2: {"wait": True}})
        self.github.add(1)
        self.other_github.add(2)
        run = self.run_dispatcher("target")
        self.wait_for(lambda: self.calls(1))
        run.send_signal(signal.SIGKILL)
        run.wait()
        with self.on("other"):
            self.once()
            self.assertEqual(self.plan(), ([], {}))
            self.assertEqual(self.status("other")["memory"]["used_gb"], 6)
            self.let_end(1)
            self.wait_for(lambda: not self.is_active(1))
            self.once()
            self.assertEqual(self.state_of("other", 2), "実行中")
        with self.on("target"):
            self.assertIn(f"メモリの空きを待ちます: {full(6, 6)}", self.once())
            self.once()
        self.assertEqual(self.state_of("target", 1), "検証中")
        self.assertFalse(self.github.pulls)
        (self.other_state / "work/2/claude/go").touch()
        with self.on("other"):
            self.until(2, "レビュー待ち")
        with self.on("target"):
            self.until(1, "レビュー待ち")

    def test_f02_21_paused_or_without_a_task(self) -> None:
        self.write_config("memory_gb = 8\n", "common")
        self.write_config(CONFIG.replace(REPOSITORY, two.OTHER) + "[limits]\nmemory_gb = 2\n", "other")
        self.other_github.add(2)
        with Lock(self.state.with_name(THIRD)):
            pass

        def pause() -> None:
            self.command("--config", "target", "pause")

        def close() -> None:
            self.command("--config", "target", "resume")
            self.github.close_issue(1)

        self.github.add(1)
        with mock.patch.object(memory, "workers_alive", lambda: {THIRD: {9: 6}}), self.on("target"):
            for give_up in (pause, close):
                self.command("resume")
                self.once()
                with Lock(self.state) as lock:  # as if it went on running
                    self.assertTrue(lock.take())
                    self.assertEqual(self.status("other")["memory"]["first"], REPOSITORY)
                    self.assertEqual(self.starts("other"), [])
                give_up()
                self.once()
                with Lock(self.state) as lock:
                    self.assertTrue(lock.take())
                    self.assertEqual(self.starts("other"), [2])

    def test_f02_24_the_reason_is_shown(self) -> None:
        with Lock(self.state.with_name(THIRD)):
            pass
        self.github.add(1)
        with mock.patch.object(memory, "workers_alive", lambda: {THIRD: {9: 6}}), self.on("target"):
            self.once()
            plan: dict[str, Any] = json.loads(self.command("plan", "--json")[1])
            self.assertEqual(plan["hold"], full(6, 6))
            shown = {"limit_gb": 6, "used_gb": 6, "first": None, "problem": None}
            self.assertEqual((plan["memory"], self.status("target")["memory"]), (shown, shown))
            self.assertIn(f"空きを待つタスク({full(6, 6)})\n  #1 ", self.command("plan")[1])
            for command in ("plan", "status"):
                self.assertIn("全体のメモリ: 6/6 GB", self.command(command)[1])
            self.start_other_without_a_record()
            for command in ("plan", "status"):
                out = self.command(command)[1]
                self.assertIn("全体のメモリ: 不明/6 GB", out)
                self.assertIn(f"新しい起動を止めている理由: {UNKNOWN.format(two.OTHER)}", out)

    def start_other_without_a_record(self) -> None:
        lock = Lock(self.other_state)
        self.addCleanup(lock.file.close)
        self.assertTrue(lock.take())

    def test_f02_26_one_dispatcher_starts_the_same(self) -> None:
        self.write_config(CONFIG + "[limits]\nworkers = 2\n")
        self.behaviour({number: {"wait": True} for number in (1, 2, 3)})
        for number in (3, 1, 2):
            self.github.add(number)
        with self.on("target"):
            plans = []
            for limit in (12, 1024):
                self.write_config(f"memory_gb = {limit}\n", "common")
                plans.append((self.plan(), json.loads(self.command("plan", "--json")[1])["hold"]))
            self.assertEqual(plans[0], plans[1])
            self.write_config("memory_gb = 12\n", "common")
            self.once()
            self.assertEqual(sorted(self.tasks()), sorted(plans[1][0][0]))
