"""F05: the configuration and the commands."""

import hashlib
import unittest
from datetime import UTC, datetime, timedelta

from helpers import CONFIG, CommandTest

from agent_dispatcher.store import State, Store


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

    def store(self):
        store = Store(self.home / ".local/state/agent-dispatcher/owner--target/state.db")
        self.addCleanup(store.close)
        return store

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
        self.store().start(1, datetime.now(UTC), datetime.now(UTC))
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
        run = store.start(1, approved, datetime.now(UTC) - timedelta(hours=25))
        store.finish(run, State.FAILED, "時間切れ", datetime.now(UTC), {})
        self.assertEqual(self.plan(), ([], {1: "失敗: 時間切れ"}))
        self.github.unlabel(1)
        self.github.label(1)
        self.assertEqual(self.plan(), ([1], {}))


if __name__ == "__main__":
    unittest.main()
