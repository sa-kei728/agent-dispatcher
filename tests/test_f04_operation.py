"""F04, F02-3 to F02-5, F02-10, F02-11, F06-7, F06-9 and F06-10: what the developer sees, and what happens when something goes wrong."""

import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from helpers import CommandTest, SandboxTest

from agent_dispatcher.config import load
from agent_dispatcher.shared import WEEK, WINDOWS
from agent_dispatcher.store import Kind, State
from agent_dispatcher.worker import GO_ON, Workers, times

ROOT = Path(__file__).resolve().parent.parent
OVERLOADED = {"error": "API Error: 529 Overloaded", "error_type": "overloaded_error"}


class Base(SandboxTest):
    def later(self):
        """Let the time pass that a task waits for."""
        self.store().db.execute(
            "UPDATE task SET wake_at = ? WHERE wake_at IS NOT NULL", (datetime.now(UTC).isoformat(),)
        )

    def approve_again(self, number):
        self.github.unlabel(number)
        self.github.label(number)

    def arguments(self, number):
        path = self.state / "work" / str(number) / "claude/arguments"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class StatusTest(CommandTest):
    def test_f04_1_and_f04_3_every_reason_says_what_to_do(self):
        store, now = self.store(), datetime.now(UTC)
        for number, kind in enumerate(Kind, 1):
            run = store.start(number, f"題名{number}", now, now - timedelta(minutes=number))
            store.finish(run, now, {}, State.VERIFYING)
            store.db.execute("UPDATE task SET state = ?, kind = ?, reason = ?, pull = ? WHERE issue = ?",
                             (kind.state.value, kind.name, f"説明{number}", 100 + number, number))  # fmt: skip
        out = self.command("status")[1]
        for number, kind in enumerate(Kind, 1):
            with self.subTest(kind.name):
                self.assertIn(f"#{number} 題名{number}\n  {kind.state}、経過{number}分、PR: https://github.com/", out)
                one = self.command("status", str(number))[1]
                for part in (kind.label, f"説明{number}", f"次にできること: {kind.next_step}"):
                    self.assertIn(part, one)
                self.assertTrue(kind.next_step)

    def test_f04_5_a_kill_while_writing(self):
        store, now = self.store(), datetime.now(UTC)
        store.start(1, "題名", now, now)
        code = f"""
import sys, time
from pathlib import Path
from agent_dispatcher.store import State, Store
store = Store(Path({str(self.state / "state.db")!r}))
store.db.execute("PRAGMA cache_size = 1")  # so that a part of the change is in the file already
with store.change():
    store._move(1, State.VERIFYING)
    for number in range(100):
        store.db.execute("INSERT INTO fact VALUES (?, ?)", (str(number), "x" * 5000))
    store.db.execute("UPDATE run SET ended_at = 'x'")
    print("half", flush=True)
    time.sleep(60)
"""
        writer = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE)
        self.addCleanup(writer.stdout.close)
        self.assertEqual(writer.stdout.readline(), b"half\n")
        writer.send_signal(signal.SIGKILL)
        writer.wait()
        code, out, err = self.command("status")
        self.assertEqual((code, "実行中、経過" in out), (0, True), err)
        self.assertEqual(len(self.store().open_runs()), 1)

    def test_commands_that_do_not_fit_the_state(self):
        store, now = self.store(), datetime.now(UTC)
        store.start(1, "題名", now, now)
        for command in ("retry", "discard"):
            code, _, err = self.command(command, "1")
            self.assertEqual((code, "実行中" in err), (1, True))
            self.assertIn("記録がない", self.command(command, "2")[2])


class SystemdTest(CommandTest):
    def setUp(self):
        """Programs that cannot reach systemd as often as the file "failures" has lines."""
        super().setUp()
        self.calls, self.failures = self.home / "calls", self.home / "failures"
        self.started = self.home / "logs/unit.txt"  # systemd makes it when it starts a Worker
        program = self.home / "bin/systemctl"
        program.parent.mkdir()
        program.write_text(
            f"""#!/bin/sh
echo "$*" >> {self.calls}
if [ -s {self.failures} ]; then
    head -1 {self.failures} | grep -q started && touch {self.started}
    sed -i 1d {self.failures}
    echo "Failed to get properties: Transport endpoint is not connected" >&2
    exit 1
fi
echo active
""",
            encoding="utf-8",
        )
        program.chmod(0o755)
        shutil.copy(program, program.with_name("systemd-run"))
        for patch in (mock.patch.dict(os.environ, PATH=f"{program.parent}:{os.environ['PATH']}"),
                      mock.patch("agent_dispatcher.worker.SYSTEMD_PAUSE", 0.01)):  # fmt: skip
            patch.start()
            self.addCleanup(patch.stop)
        self.workers = Workers(load(self.folder / "target.toml"))

    def test_a_short_failure_of_systemd_is_not_the_end(self):
        self.failures.write_text("x\nx\n", encoding="utf-8")
        self.assertTrue(self.workers.running(1))
        self.failures.write_text("x\nx\n", encoding="utf-8")
        self.calls.unlink()
        self.workers.stop(1)
        self.assertEqual(
            [line.split()[1] for line in self.calls.read_text(encoding="utf-8").splitlines()], ["stop"] * 3
        )

    def test_a_lasting_failure_of_systemd_is_reported(self):
        self.failures.write_text("x\n" * 100, encoding="utf-8")
        with self.assertRaisesRegex(OSError, "Transport endpoint is not connected"):
            self.workers.running(1)
        with self.assertRaisesRegex(OSError, "Transport endpoint is not connected"):
            self.start()

    def start(self):
        """Start a Worker, and return how often systemd was asked to."""
        self.calls.unlink(missing_ok=True)
        self.workers._start(self.started.parent, 1, ["true"], self.home)
        return len(self.calls.read_text(encoding="utf-8").splitlines())

    def test_a_start_is_tried_again(self):
        self.failures.write_text("x\nx\n", encoding="utf-8")
        self.assertEqual(self.start(), 3)

    def test_a_start_without_an_answer_does_not_lead_to_a_second_worker(self):
        self.failures.write_text("x\nstarted\n", encoding="utf-8")
        self.assertEqual(self.start(), 2)
        self.failures.write_text("x\n", encoding="utf-8")  # the file of an earlier start does not count
        self.assertEqual(self.start(), 2)


class OperationTest(Base):
    def test_f04_2_logs_of_a_running_task_and_of_all_runs(self):
        self.github.add(1)
        self.behaviour({1: [{"shell": "echo first-run; exit 1", "sleep": 4}, {"shell": "echo second-run; exit 1"}]})
        self.once()
        self.wait_for(lambda: "first-run" in self.command("logs", "1")[1])
        self.assertTrue(self.is_active(1))
        self.assertIn('"result"', self.command("logs", "1", "--follow")[1])  # waits for the end
        self.until(1, "失敗")
        self.command("retry", "1")
        self.once()
        self.until(1, "失敗")
        out = self.command("logs", "1")[1]
        self.assertLess(out.index("first-run"), out.index("second-run"))

    def test_f04_4_pause(self):
        self.github.add(1)
        self.behaviour({1: {"sleep": 3}})
        self.once()
        self.command("pause")
        self.github.add(2)
        self.until(1, "レビュー待ち")
        for _ in range(2):
            self.once()  # each one is a new Dispatcher
        self.assertNotIn(2, self.tasks())
        self.command("resume")
        self.until(2, "レビュー待ち")

    def test_f01_9_agent_chat_during_a_run(self):
        self.github.add(1)
        self.behaviour({1: {"sleep": 3}})
        self.once()
        self.github.label(1, "agent:chat")
        self.github.add(2, labels=["agent:chat"])
        self.once()
        self.assertTrue(self.is_active(1))
        self.assertEqual(json.loads(self.command("status", "--json")[1])["chat"], [1, 2])
        self.assertIn(
            "agent:chatが付いている(新しく始めない。動いているものは続ける): #1、#2", self.command("status")[1]
        )
        self.until(1, "レビュー待ち")
        self.assertNotIn(2, self.tasks())
        self.github.unlabel(2, "agent:chat")
        self.until(2, "レビュー待ち")

    def test_f04_6_transient_failures_are_tried_again_and_others_are_not(self):
        self.github.add(1)
        self.github.add(2)
        self.behaviour({1: OVERLOADED, 2: {"error": "x"}})
        for runs in (1, 2, 3):
            self.once()
            self.wait_for(lambda: not self.is_active(1) and not self.is_active(2))
            self.once()
            self.once()  # not before the time has come
            task = self.tasks()[1]
            self.assertEqual((len(task["runs"]), task["kind"]), (runs, "一時的な障害"))
            self.assertEqual(task["state"], "失敗" if runs == 3 else "実行中")
            self.later()
        for _ in range(2):
            self.once()
        self.assertEqual([len(self.tasks()[n]["runs"]) for n in (1, 2)], [3, 1])
        self.assertEqual(self.tasks()[2]["kind"], "そのほかの失敗")
        self.assertEqual([len(self.github.issues[n]["comments"]) for n in (1, 2)], [1, 1])
        self.behaviour()
        self.command("retry", "1")
        self.until(1, "レビュー待ち")

    def test_f04_6_an_interrupted_worker_goes_on_in_its_session(self):
        self.github.add(1)
        self.behaviour({1: [OVERLOADED, {}]})
        self.once()
        self.wait_for(lambda: not self.is_active(1))
        self.once()
        self.later()
        self.until(1, "レビュー待ち")
        first, second = self.arguments(1)
        self.assertNotIn("--resume", first)
        self.assertEqual(second[second.index("--resume") + 1], "session-1")

    def test_f02_10_every_start_tells_the_limit_and_the_time(self):
        self.github.add(1)
        self.behaviour({1: [OVERLOADED, {}]})
        prompts = []
        for minutes, prepare in ((25, lambda: None), (35, self.later), (45, lambda: self.approve_again(1))):
            self.write_config(self.config + f"task_minutes = {minutes}\n")
            prepare()
            before = datetime.now(UTC).replace(microsecond=0)
            self.once()
            prompts.append(prompt := (self.state / "input/1/prompt.txt").read_text(encoding="utf-8"))
            start, limit, end = re.search(
                r"この回は(\S+)に始まり、(\d+)分の上限で、(\S+)に強制終了される", prompt
            ).groups()
            self.assertEqual(int(limit), minutes)
            self.assertTrue(before <= datetime.fromisoformat(start) <= datetime.now(UTC), start)
            self.assertEqual(datetime.fromisoformat(end) - datetime.fromisoformat(start), timedelta(minutes=minutes))
            self.assertIn(f"{(datetime.fromisoformat(end) - timedelta(minutes=10)).isoformat()}を過ぎたら", prompt)
            self.assertIn("長いテストや測定の前にコミットする", prompt)
            self.wait_for(lambda: not self.is_active(1))
            self.once()
        self.assertEqual([GO_ON in prompt for prompt in prompts], [False, True, False])
        self.assertIn("この作業は続きです", prompts[2])

    def test_f02_10_a_short_limit_leaves_half_of_it(self):
        found = times(datetime(2026, 1, 1, tzinfo=UTC), 1)
        self.assertEqual((found["end"], found["wrap_up"]), ("2026-01-01T00:01:00+00:00", "2026-01-01T00:00:30+00:00"))

    def test_f02_11_the_worker_leaves_the_workflows_alone(self):
        self.github.add(1)
        self.behaviour({1: {"report": {"outcome": "failed"}}})
        for prepare, again in ((lambda: None, False), (lambda: self.command("retry", "1"), True)):
            prepare()
            self.once()
            prompt = (self.state / "input/1/prompt.txt").read_text(encoding="utf-8")
            self.assertEqual("この作業は続きです" in prompt, again)
            (rule,) = [line for line in prompt.splitlines() if ".github/workflows/の下のファイルを変えない" in line]
            self.assertRegex(rule, "受け入れ条件.*needs_decision.*questions.*要らないとき.*follow_ups")
            self.until(1, "失敗")

    def test_f04_6_github_fails_while_publishing(self):
        self.github.add(1)
        answer = self.github.answer
        broken = {"data": None, "errors": [{"message": "Something went wrong"}]}
        self.github.answer = lambda query, values: broken if "createPullRequest(" in query else answer(query, values)
        self.until(1, "公開中")
        for _ in range(2):
            self.assertEqual(self.tasks()[1]["state"], "公開中")
            self.later()
            self.once()
        self.assertEqual((self.tasks()[1]["state"], self.tasks()[1]["kind"]), ("失敗", "一時的な障害"))
        self.github.answer = answer
        self.command("retry", "1")
        self.until(1, "レビュー待ち")
        self.assertEqual(len(self.github.pulls), 1)

    def test_f04_7_the_computer_stopped(self):
        self.github.add(1)
        self.behaviour({1: {"shell": "true", "sleep": 60}})  # no commit that the kill could cut in two
        self.once()
        self.wait_for(lambda: self.calls(1))
        subprocess.run(["systemctl", "--user", "kill", "--signal=KILL", self.unit(1)], capture_output=True)
        self.wait_for(lambda: not self.is_active(1))
        next((self.state / "logs/1").rglob("end")).unlink()
        for _ in range(3):
            self.once()
        self.assertEqual((self.tasks()[1]["state"], self.calls(1)), ("要確認", 1))
        self.assertEqual(len(self.github.issues[1]["comments"]), 1)
        self.approve_again(1)
        self.once()
        self.assertEqual(self.calls(1), 1)
        self.behaviour()
        self.command("retry", "1")
        self.until(1, "レビュー待ち")

    def test_f04_7_the_records_are_lost(self):
        self.github.add(1)
        self.until(1, "レビュー待ち")
        (self.state / "state.db").unlink()
        for _ in range(2):
            self.once()
        self.assertEqual((self.tasks()[1]["state"], self.calls(1)), ("要確認", 1))
        self.command("retry", "1")
        self.until(1, "レビュー待ち")
        self.assertEqual(len(self.github.pulls), 1)

    def test_f03_6_and_f01_5_killed_again_and_again(self):
        """A real process, killed at any moment. Every task still gets one Worker, one pull request, and one of each issue."""
        self.write_config(self.config + "[[verify]]\nname = 'tests'\ncommand = 'sleep 1'\n")
        seed = os.environ.get("SEED") or str(random.randrange(10**6))
        chance = random.Random(seed)
        print(f"SEED={seed} repeats this run")  # run_tests.py shows it when the test fails
        numbers = (1, 2, 3)
        for number in numbers:
            self.github.add(number)
        found = {number: [{"type": "Task", "title": f"found by {number}", "body": "x"}] for number in numbers}
        self.behaviour({number: {"sleep": 1, "report": {"follow_ups": found[number]}} for number in numbers})
        env, kills = os.environ | {"PYTHONPATH": str(ROOT)}, 0
        deadline = time.monotonic() + 200  # a busy computer needs 100
        while {task["state"] for task in self.tasks().values()} != {"レビュー待ち"} or len(self.tasks()) < 3:
            self.assertLess(time.monotonic(), deadline, self.tasks())
            run = subprocess.Popen([sys.executable, "-m", "agent_dispatcher", "run"], env=env, cwd=self.home,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
            time.sleep(chance.uniform(0.6, 3.5))
            run.kill()
            run.wait()
            kills += 1
            for (
                number,
                task,
            ) in self.tasks().items():  # the only state that needs a person, when the start was cut in two
                if task["state"] == "要確認":
                    self.assertEqual(self.calls(number), 0)
                    self.command("retry", str(number))
        self.assertGreater(kills, 2)
        self.assertEqual([self.calls(number) for number in numbers], [1, 1, 1])
        self.assertEqual(
            sorted(pull["head"] for pull in self.github.pulls), [f"agent/issue-{number}" for number in numbers]
        )
        titles = [issue["title"] for issue in self.github.issues.values() if issue["title"].startswith("found")]
        self.assertEqual(sorted(titles), [f"found by {number}" for number in numbers])

    def test_f04_8_github_is_not_reachable(self):
        self.github.add(1)
        self.behaviour({1: {"wait": True}})
        self.once()
        self.github.add(2)
        answer = self.github.change_answer
        for change, status in (
            (lambda _: b"", None),
            (lambda found: json.dumps(found).encode()[:-20], None),
            (answer, 502),
        ):
            self.github.change_answer, self.github.status = change, status
            self.assertIn("GitHubの確認を途中でやめました", self.once())
            self.assertEqual((list(self.tasks()), self.is_active(1)), ([1], True))
        self.github.change_answer, self.github.status = answer, None
        self.let_end(1)
        self.until(2, "レビュー待ち")
        self.until(1, "レビュー待ち")

    def test_f04_10_a_decision_does_not_stop_the_others(self):
        self.github.add(1)
        self.behaviour({1: {"report": {"outcome": "needs_decision", "questions": ["?"]}}})
        self.until(1, "判断待ち")
        self.github.add(2)
        self.github.add(3)["blockers"] = [1]
        self.until(2, "レビュー待ち")
        self.assertNotIn(3, self.tasks())

    def test_f04_12_the_approval_is_taken_back(self):
        for number in (1, 2, 3):
            self.github.add(number)
        self.behaviour({1: {"sleep": 60}, 2: {"sleep": 60}, 3: {"wait": True}})
        self.once()
        self.wait_for(lambda: all(self.calls(number) for number in (1, 2, 3)))
        self.github.close_issue(1)
        self.github.unlabel(2)
        self.once()
        self.wait_for(lambda: not self.is_active(1) and not self.is_active(2), 32)
        self.assertTrue(self.is_active(3))
        self.let_end(3)
        self.once()
        self.assertEqual(
            [(self.tasks()[n]["state"], self.tasks()[n]["kind"]) for n in (1, 2)], [("停止", "許可の取り消し")] * 2
        )
        self.github.label(2)
        self.behaviour()
        self.until(2, "レビュー待ち")

    def test_a_stop_during_the_verification(self):
        self.write_config(self.config + "[[verify]]\nname = 'long'\ncommand = 'sleep 60'\n")
        self.github.add(1)
        self.until(1, "検証中")
        self.wait_for(lambda: self.is_active(1))
        self.assertEqual(self.command("cancel", "1")[0], 0)
        self.assertEqual(self.until(1, "停止", "失敗")["state"], "停止")

    def test_discard(self):
        self.github.add(1)
        locked = "mkdir -p d/e && touch d/e/f && chmod 500 d/e && chmod 0 d && ln -s / root"
        self.behaviour({1: {"shell": locked}})
        self.until(1, "失敗")
        self.assertEqual(self.command("discard", "1")[0], 0)
        self.assertEqual((list((self.state / "work").iterdir()), self.tasks()), ([], {}))
        self.assertEqual(len(self.store().start_times()), 1)  # it still counts


class LimitTest(Base):
    config = "\n".join(line for line in SandboxTest.config.splitlines() if "workers" not in line) + "\nworkers = 2\n"

    def test_f02_3_not_more_workers_than_allowed(self):
        for number in range(1, 6):
            self.github.add(number)
        self.behaviour({number: {"sleep": 4} for number in range(1, 6)})
        most, deadline = 0, time.monotonic() + 9
        while time.monotonic() < deadline:
            self.once()
            most = max(most, sum(self.is_active(number) for number in range(1, 6)))
        self.assertEqual(most, 2)
        self.assertGreater(len(self.tasks()), 2)

    def test_f02_4_the_next_one_starts_by_itself(self):
        self.write_config(self.config + "check_seconds = 10\n")
        for number in (1, 2, 3):
            self.github.add(number)
        self.behaviour({2: {"sleep": 30}})
        env = os.environ | {"PYTHONPATH": str(ROOT)}
        run = subprocess.Popen([sys.executable, "-m", "agent_dispatcher", "run"], env=env, cwd=self.home,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
        self.addCleanup(run.wait)
        self.addCleanup(run.kill)
        self.wait_for(lambda: self.calls(1))
        self.wait_for(lambda: self.calls(3), 15)
        self.assertTrue(self.is_active(2))

    def test_f01_8_pull_requests_that_wait_for_a_review(self):
        self.write_config(self.config + "waiting_for_review = 1\n")
        self.github.add(1)
        self.until(1, "レビュー待ち")
        self.github.add(2)
        for _ in range(2):
            self.once()
        self.assertNotIn(2, self.tasks())
        self.assertIn("レビュー待ちの上限(1)", self.command("plan")[1])
        self.github.pulls[0]["state"] = "MERGED"
        self.github.close_issue(1)
        self.until(2, "レビュー待ち")

    def test_f02_5_starts_in_a_day(self):
        self.write_config(self.config.replace("starts_per_day = 20", "starts_per_day = 1"))
        self.github.add(1)
        self.until(1, "レビュー待ち")
        self.github.add(2)
        for _ in range(2):
            self.once()  # each one is a new Dispatcher
        self.assertNotIn(2, self.tasks())
        change = "UPDATE run SET started_at = ?"
        self.store().db.execute(change, ((datetime.now(UTC) - timedelta(hours=23, minutes=59)).isoformat(),))
        self.once()
        self.assertNotIn(2, self.tasks())
        self.store().db.execute(change, ((datetime.now(UTC) - timedelta(hours=24, seconds=1)).isoformat(),))
        self.until(2, "レビュー待ち")

    def test_f06_7_the_limit_of_claude(self):
        for number in (1, 2):
            self.github.add(number)
        self.write_config(self.config.replace("workers = 2", "workers = 1"))
        reset = int(time.time()) + 9
        error = {"error": "limit reached", "error_type": "rate_limit_error"}
        self.behaviour({1: [error | {"rejected": {"resetsAt": reset}}, error | {"rejected": {}}, {}]})
        self.until(1, "利用制限待ち", seconds=8)
        self.once()
        self.assertEqual((self.calls(1), list(self.tasks())), (1, [1]))
        self.assertLess(time.time(), reset, "the test was too slow")
        self.assertIn("Claudeの利用制限", self.command("status")[1])
        self.wait_for(lambda: time.time() > reset)
        self.once()  # goes on by itself, and this time the end of the limit is not known
        self.wait_for(lambda: self.calls(1) == 2 and not self.is_active(1))
        for _ in range(3):
            self.once()
        self.assertEqual((self.tasks()[1]["state"], self.calls(1), list(self.tasks())), ("利用制限待ち", 2, [1]))
        self.command("resume")
        self.until(1, "レビュー待ち")
        self.assertEqual([("--resume" in words) for words in self.arguments(1)], [False, True, True])

    def test_f06_7_a_wrong_login(self):
        self.github.add(1)
        self.behaviour({1: [{"error": "401", "error_type": "authentication_error"}, {}]})
        self.assertEqual(self.until(1, "失敗")["kind"], "認証エラー")
        self.github.add(2)
        for _ in range(2):
            self.once()
        self.assertNotIn(2, self.tasks())
        self.command("resume")
        self.command("retry", "1")
        self.until(1, "レビュー待ち")
        self.until(2, "レビュー待ち")

    def test_f06_9_the_share_of_the_limit(self):
        self.write_config(self.config + "stop_at_5h_percent = 90\nstop_at_week_percent = 80\n")
        reset, number = time.time() + 3600, 0
        for name, share, starts in (
            ("five_hour", 0.89, True),
            ("seven_day", 0.79, True),
            ("five_hour", 0.9, False),
            ("seven_day", 0.8, False),
        ):
            with self.subTest(name, share=share):
                self.shared().forget(WINDOWS)
                self.store().db.execute("DELETE FROM task")
                self.github.issues.clear()
                first, second, late = number + 1, number + 2, number + 3
                number += 3
                usage = {"usage": {name: {"utilization": share, "resetsAt": reset}}}
                self.behaviour({first: usage, second: {"wait": True}})
                self.github.add(first)
                self.github.add(second)
                self.once()
                self.wait_for(lambda first=first: not self.is_active(first))
                self.once()
                self.github.add(late)
                self.once()
                self.assertEqual((late in self.tasks(), self.is_active(second)), (starts, True))
                self.let_end(second)
                self.until(second, "レビュー待ち")  # the one that runs goes on to its end
                if starts:
                    self.until(late, "レビュー待ち")  # before the next round deletes its record
        self.tell(WEEK, 80, time.time() - 1)
        self.until(number, "レビュー待ち")

    def test_f06_10_resume_forgets_the_share_of_the_limit(self):
        self.write_config(self.config + "stop_at_week_percent = 80\n")
        reset = time.time() + 3600
        self.tell(WEEK, 80, reset)
        self.behaviour({1: {"usage": {"seven_day": {"utilization": 0.8, "resetsAt": reset}}}})
        self.github.add(1)
        self.once()
        self.assertNotIn(1, self.tasks())
        self.command("pause")
        self.command("resume")
        self.once()
        self.assertNotIn(1, self.tasks())  # it only ended the pause
        self.command("resume")
        self.until(1, "レビュー待ち")
        self.github.add(2)
        self.once()
        self.assertNotIn(2, self.tasks())  # the Worker of #1 told the share again


if __name__ == "__main__":
    unittest.main()
