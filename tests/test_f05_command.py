"""F05: the configuration and the commands."""

import hashlib
import json
import os
import subprocess
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from helpers import CONFIG, CommandTest, SandboxTest

from agent_dispatcher import config
from agent_dispatcher.store import Kind, State


class ConfigTest(CommandTest):
    def test_f05_6_problems_of_the_configuration(self):
        cases = {
            "unknown": (CONFIG + "colour = 1", "colour: 知らない項目"),
            "unknown in a table": (CONFIG + "[limits]\nworker = 1", "limits.worker: 知らない項目"),
            "missing": ('repository = "a/b"', "approvers: 必ず書いてください"),
            "nobody may approve": ('repository = "a/b"\napprovers = []', "approvers: 一覧を書いてください"),
            "out of range": (CONFIG + "[limits]\nworkers = 0", "limits.workers: 1から16"),
            "true is not a number": (CONFIG + "[limits]\nworkers = true", "limits.workers: 1から16"),
            "percent": (CONFIG + "[limits]\nstop_at_5h_percent = 101", "limits.stop_at_5h_percent: 1から100"),
            "repository": ('repository = "a/b/c"\napprovers = ["x"]', "repository: 所有者/リポジトリ"),
            "every host": (CONFIG + '[sandbox]\nhosts = ["*"]', "sandbox.hosts: example.com"),
            "home": (CONFIG + '[sandbox]\nread = ["~"]', "sandbox.read: ~: 認証情報"),
            "root": (CONFIG + '[sandbox]\nwrite = ["/"]', "sandbox.write: /: 認証情報"),
            "tokens": (CONFIG + '[sandbox]\nread = ["~/.config/agent-dispatcher"]', "認証情報"),
            "below the keys": (CONFIG + '[sandbox]\nread = ["~/.ssh/keys"]', "認証情報"),
            "around the state": (CONFIG + '[sandbox]\nread = ["~/x/../.local"]', "認証情報"),
            "pattern": (CONFIG + '[sandbox]\nread = ["/opt/*"]', "sandbox.read: /opt/*"),
            "verify": (CONFIG + '[[verify]]\nname = "a"', "verify[1].command: 必ず"),
            "not a table": (CONFIG + "limits = 3", "limits.: 表として"),
            "not TOML": ("repository =", "読めません"),
        }
        for name, (text, message) in cases.items():
            with self.subTest(name):
                self.write_config(text)
                code, out, err = self.command("plan")
                self.assertEqual((code, out), (2, ""))
                self.assertIn(message, err)
        self.assertEqual(self.github.requests, [])

    def test_f05_6_all_problems_at_once(self):
        self.write_config("a = 1\n[limits]\nb = 2")
        err = self.command("plan")[2]
        for name in ("a:", "limits.b:", "repository:", "approvers:"):
            self.assertIn(name, err)

    def test_f05_6_token_file(self):
        self.write_token("github-token", "secret-value", mode=0o644)
        code, _, err = self.command("plan")
        self.assertEqual(code, 2)
        self.assertIn("chmod 600", err)
        self.write_token("github-token", "secret value")
        code, _, err = self.command("plan")
        self.assertEqual(code, 2)
        self.assertNotIn("secret", err)
        (self.folder / "github-token").unlink()
        self.assertEqual(self.command("plan")[0], 2)

    def test_starts_per_day_without_a_setting(self):
        self.write_config(CONFIG)
        self.assertEqual(config.load(config.find(None)).limits.starts_per_day, 40)

    def test_choosing_a_configuration(self):
        self.assertEqual(self.command("--config", "none", "plan")[0], 2)
        self.write_config(CONFIG, "second")
        code, _, err = self.command("plan")
        self.assertEqual(code, 2)
        self.assertIn("second、target", err)
        self.assertEqual(self.command("--config", "second", "plan")[0], 0)
        self.assertEqual(self.command("--config", str(self.folder / "second.toml"), "plan")[0], 0)


class PlanCommandTest(CommandTest):
    def files(self):
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
                for path in self.home.rglob("*")}  # fmt: skip

    def test_f05_7_shows_the_order_and_the_reasons_and_changes_nothing(self):
        for number in (1, 2, 3):
            self.github.add(number)
        self.github.add(4, title="だれかの依頼", ready_by="stranger")
        before = self.files()
        code, out, _ = self.command("plan")
        self.assertEqual(code, 0)
        self.assertEqual(
            out,
            "次に始めるタスク\n  1. #1 題名1\n  2. #2 題名2\n"
            "空きを待つタスク(同時に動くWorkerの上限(2))\n  #3 題名3\n"
            "始めないタスク\n  #4 だれかの依頼\n      許可者ではない人がagent:readyを付けた\n",
        )
        self.assertEqual(self.files(), before)
        self.store().start(1, "題名1", datetime.now(UTC), datetime.now(UTC))
        before = self.files()
        self.assertEqual(self.plan(), ([2], {1: "実行中", 4: "許可者ではない人がagent:readyを付けた"}))
        self.assertEqual(self.files(), before)
        self.assertFalse([request for request in self.github.requests if "mutation" in request["query"]])

    def test_places(self):
        store, now = self.store(), datetime.now(UTC)
        for number in (1, 2, 3):
            self.github.add(number)
        hour = timedelta(hours=1)
        store.set_fact("usage", {"5時間枠": {"percent": 89, "resets_at": (now + hour).timestamp()}})
        self.assertEqual(self.plan()[0], [1, 2])
        store.set_fact("usage", {"5時間枠": {"percent": 90, "resets_at": (now + hour).timestamp()}})
        self.assertIn("5時間枠を90%使った", self.command("plan")[1])
        self.assertEqual(self.plan()[0], [])
        store.set_fact("usage", {"5時間枠": {"percent": 90, "resets_at": (now - hour).timestamp()}})
        self.assertEqual(self.plan()[0], [1, 2])
        store.set_fact("usage", {"週の枠": {"percent": 80, "resets_at": (now + hour).timestamp()}})
        self.assertEqual(self.plan()[0], [])
        store.set_fact("usage", {})
        store.set_fact("paused", True)
        self.assertIn("一時停止中", self.command("plan")[1])
        self.assertEqual(self.plan()[0], [])

    def test_records(self):
        store = self.store()
        issue = self.github.add(1)
        approved = datetime.fromisoformat(issue["labeled"][0]["createdAt"])
        run = store.start(1, "題名1", approved, datetime.now(UTC) - timedelta(hours=25))
        store.finish(run, datetime.now(UTC), {}, State.FAILED, Kind.TIME)
        self.assertEqual(self.plan(), ([], {1: "失敗: 時間切れ"}))
        self.github.unlabel(1)
        self.github.label(1)
        self.assertEqual(self.plan(), ([1], {}))


class WithoutTerminalTest(SandboxTest):
    """F05-3: the commands as programs of their own, without a terminal."""

    config = SandboxTest.config + "check_seconds = 10\n"

    def start(self, *args):
        root = Path(__file__).resolve().parent.parent
        env = os.environ | {"PYTHONPATH": str(root)}
        return subprocess.Popen([sys.executable, "-m", "agent_dispatcher", *args], stdin=subprocess.DEVNULL, cwd=self.home, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)  # fmt: skip

    def finish(self, process, timeout=60):
        out = process.communicate(timeout=timeout)[0]
        return process.returncode, out

    def test_f05_3_check_run_status_stop(self):
        code, out = self.finish(self.start("check"))
        self.assertEqual((code, out.count("OK ")), (0, 6), out)
        self.assertEqual(self.finish(self.start("status"))[0], 0)
        self.assertEqual(self.finish(self.start("stop")), (0, "Dispatcherは動いていません\n"))
        self.github.add(1)
        self.behaviour({1: {"sleep": 3}})
        run = self.start("run")
        self.addCleanup(run.kill)
        self.wait_for(lambda: self.calls(1), process=run)
        self.assertTrue(json.loads(self.finish(self.start("status", "--json"))[1])["running"])
        code, out = self.finish(self.start("run"))  # F04-9: a second one
        self.assertEqual(code, 1)
        self.assertIn("もう動いています", out)
        self.github.add(2)
        self.assertEqual(self.finish(self.start("stop"))[0], 0)
        code, out = self.finish(run)  # waits for the Worker, and starts nothing new
        self.assertNotIn(2, self.tasks())
        self.assertEqual(code, 0, out)
        self.assertEqual(self.tasks()[1]["state"], "レビュー待ち")
        self.assertEqual(self.finish(self.start("cancel", "9"))[0], 1)
        self.assertEqual(self.finish(self.start("--config", "none", "check"))[0], 2)
        self.assertEqual(self.finish(self.start("unknown"))[0], 2)

    def test_f05_3_stop_now(self):
        self.github.add(1)
        self.behaviour({1: {"sleep": 60}})
        run = self.start("run")
        self.addCleanup(run.kill)
        self.wait_for(lambda: self.calls(1), process=run)
        code, out = self.finish(self.start("stop", "--now"))
        self.assertEqual(code, 0, out)
        code, out = self.finish(run, 35)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.tasks()[1]["state"], "停止")

    def test_f05_6_old_claude_code(self):
        self.behaviour(version="2.1.357")
        self.github.add(1)
        for command in (["check"], ["run", "--once"]):
            code, out = self.finish(self.start(*command))
            self.assertEqual(code, 1)
            self.assertIn("claudeが古すぎます: 2.1.357。2.1.358以降", out)
        self.assertEqual(self.tasks(), {})

    def test_f04_8_github_does_not_answer(self):
        self.github.add(1)
        self.github.change_answer = lambda answer: b"<html>"
        self.assertIn("GitHubの確認を途中でやめました", self.once())
        self.assertEqual(self.tasks(), {})


if __name__ == "__main__":
    unittest.main()
