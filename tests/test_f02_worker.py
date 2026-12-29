"""F02 and F01-5, F01-6: Workers start, end, and never start twice."""

import subprocess
import unittest
from datetime import UTC, datetime

from helpers import SandboxTest

from agent_dispatcher.store import Store

COMMIT = "echo {0} > a.txt && git add -A && git commit --quiet --message={0} && echo draft > draft.txt && git log --oneline | wc -l"


class WorkerTest(SandboxTest):
    def test_f02_2_separate_folders_and_the_results(self):
        self.github.add(1)
        self.github.add(2)
        self.github.add(3)
        self.behaviour({
            1: {"shell": COMMIT.format("one"), "sleep": 1},
            2: {"shell": COMMIT.format("two"), "sleep": 1, "no_numbers": True},
            3: {"report": {"outcome": "needs_decision", "questions": ["どちらにしますか"]}},
        })  # fmt: skip
        self.work_until_ended(1, 2, 3)
        for number, text in ((1, "one"), (2, "two")):
            repo = self.state / "work" / str(number) / "repo"
            self.assertIn("コミットしていない変更が1件残っている: draft.txt", self.tasks()[number]["reason"])
            self.assertEqual((repo / "a.txt").read_text(encoding="utf-8"), f"{text}\n")
            self.assertEqual(self.git("branch", "--show-current", cwd=repo).strip(), f"agent/issue-{number}")
            self.assertEqual(self.output(number, "shell")["stdout"].strip(), "2")
        self.assertEqual((self.origin / "a.txt").read_text(encoding="utf-8"), "a\n")
        self.assertEqual(self.git("branch", "--format=%(refname:short)").split(), ["main"])
        tasks = self.tasks()
        self.assertEqual([tasks[n]["state"] for n in (1, 2, 3)], ["失敗", "失敗", "判断待ち"])
        self.assertEqual(tasks[3]["reason"], "どちらにしますか")
        self.assertIn("1秒、215トークン、推定0.50ドル", self.command("status", "1")[1])  # F06-8
        self.assertIn("1秒、不明、推定不明", self.command("status", "2")[1])

    def test_f01_5_never_two_workers_for_one_issue(self):
        self.github.add(1)
        self.behaviour({1: {"sleep": 60}})
        self.once()  # this Dispatcher ends right after the start
        self.wait_for(lambda: self.calls(1))
        for _ in range(3):
            self.once()
        self.github.unlabel(1)
        self.github.label(1)  # a new approval while the Worker runs
        self.once()
        self.assertEqual((self.calls(1), len(self.tasks()[1]["runs"])), (1, 1))
        self.assertTrue(self.is_active(1))

    def test_f01_5_a_crash_between_the_record_and_the_start(self):
        issue = self.github.add(1)
        store = Store(self.state / "state.db")
        store.start(1, "題名1", datetime.fromisoformat(issue["labeled"][0]["createdAt"]), datetime.now(UTC))
        store.close()
        self.once()
        self.once()
        self.assertEqual((self.tasks()[1]["state"], self.calls(1)), ("要確認", 0))

    def test_f01_6_claude_is_not_called_without_a_task(self):
        self.github.add(1, ready_by="stranger")
        for _ in range(10):
            self.once()
        self.assertEqual(self.tasks(), {})
        self.assertFalse((self.state / "logs").exists())

    def test_reasons_of_failures(self):
        cases = {
            1: ({"error": "401 Invalid bearer token", "exit": 0}, "Claude Codeのエラー: 401 Invalid bearer token"),
            2: ({"silent": True}, "Claude Codeのエラー: success"),
            3: ({"report": {"outcome": "maybe"}}, "報告の形式が違う"),
            4: ({"exit": 1}, "Claude Codeのエラー: exit-code"),
        }
        self.behaviour({number: todo for number, (todo, _) in cases.items()})
        for numbers in ((1, 2, 3), (4,)):  # three at a time
            for number in numbers:
                self.github.add(number)
            self.work_until_ended(*numbers)
        for number, (_, reason) in cases.items():
            with self.subTest(number):
                task = self.tasks()[number]
                self.assertEqual((task["state"], task["reason"]), ("失敗", reason))

    def test_f02_7_cancel_one_worker(self):
        self.github.add(1)
        self.github.add(2)
        self.behaviour({1: {"shell": COMMIT.format("one"), "sleep": 60}, 2: {"wait": True}})
        self.once()
        self.wait_for(lambda: (self.state / "work/1/repo/draft.txt").exists() and self.calls(2))
        self.assertEqual(self.command("cancel", "1")[0], 0)
        self.wait_for(lambda: not self.is_active(1), 30)
        self.assertTrue(self.is_active(2))
        self.let_end(2)
        self.wait_for(lambda: not self.is_active(2))
        self.once()
        self.assertEqual([self.tasks()[n]["state"] for n in (1, 2)], ["停止", "レビュー待ち"])
        self.assertTrue((self.state / "work/1/repo/draft.txt").exists())
        self.assertEqual(self.command("cancel", "1")[0], 1)

    def test_usage_is_kept(self):
        self.github.add(1)
        reset = int(datetime.now(UTC).timestamp()) + 3600
        self.behaviour({1: {"usage": {"five_hour": {"utilization": 0.9, "resetsAt": reset}}}})
        self.work_until_ended(1)
        self.github.add(2)
        self.assertIn("5時間枠を90%使った", self.command("plan")[1])
        self.assertIn("5時間枠: 90%", self.command("status")[1])


class LimitTest(SandboxTest):
    config = SandboxTest.config + "memory_gb = 1\ntask_minutes = 1\n"

    def test_f02_9_memory(self):
        self.github.add(1)
        self.github.add(2)
        self.behaviour({1: {"shell": "setsid sleep 98771 >/dev/null 2>&1 &", "eat_mb": 1500}, 2: {"wait": True}})
        self.once()
        self.wait_for(lambda: not self.is_active(1), 30)
        self.assertTrue(self.is_active(2))
        self.let_end(2)
        self.wait_for(lambda: not self.is_active(2))
        self.once()
        self.assertEqual([self.tasks()[n]["state"] for n in (1, 2)], ["失敗", "レビュー待ち"])
        self.assertEqual(self.tasks()[1]["reason"], "1 GB")
        self.assertTrue(subprocess.run(["pgrep", "-f", "sleep 98771"], capture_output=True).returncode)

    def test_f02_6_time(self):
        self.github.add(1)
        self.behaviour(
            {1: {"shell": COMMIT.format("one") + "; trap '' TERM; setsid sleep 98772 >/dev/null 2>&1 &", "sleep": 300}}
        )
        self.once()
        self.wait_for(lambda: self.calls(1))
        self.wait_for(lambda: not self.is_active(1), 95)
        self.once()
        self.assertEqual((self.tasks()[1]["state"], self.tasks()[1]["reason"]), ("失敗", "1分"))
        self.assertTrue(subprocess.run(["pgrep", "-f", "sleep 98772"], capture_output=True).returncode)
        repo = self.state / "work/1/repo"
        self.assertTrue((repo / "draft.txt").exists())  # F02-8
        self.assertEqual(len(self.git("log", "--oneline", cwd=repo).splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
