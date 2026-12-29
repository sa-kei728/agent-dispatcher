"""Tests for F07: scripts/watch_comments.py."""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import watch_comments  # noqa: E402

from agent_dispatcher.github import MARK  # noqa: E402


def at(minute):
    return f"2026-01-01T00:{minute:02}:00Z"


def comment(minute, body="返事です", own=True):
    return {"url": f"https://example.com/c{minute}", "createdAt": at(minute), "viewerDidAuthor": own, "body": body}


def item(*comments, labels=(("needs:user", 10),), now=None, number=1):
    return {
        "number": number,
        "repository": {"nameWithOwner": "o/r"},
        "labels": {"nodes": [{"name": name} for name in now or [name for name, _ in labels]]},
        "comments": {"nodes": list(comments)},
        "timelineItems": {"nodes": [{"createdAt": at(minute), "label": {"name": name}} for name, minute in labels]},
    }


class WatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.json"
        watch_comments.save(self.path, {"since": at(0), "seen": {}, "pending": {}})

    def run_main(self, *args, rounds=()):
        """Run the command. Each round is what one search finds, or the error that it raises."""
        out, err = io.StringIO(), io.StringIO()
        argv = ["watch_comments.py", "--state", str(self.path), "--interval", "0", *args]
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(watch_comments, "fetch", side_effect=rounds),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = watch_comments.main()
        return code, out.getvalue(), err.getvalue()

    def found(self, *items):
        state = {"since": at(0), "seen": {}, "pending": {}}
        watch_comments.collect(list(items), state)
        return state["pending"]

    def test_finds_a_comment_of_the_user(self):
        """F07-1: the number and the link of the first new comment, and nothing of its text (F07-7)."""
        code, out, _ = self.run_main(rounds=[[item()], [item(comment(11, "秘密の返事"), comment(12))]])
        self.assertEqual((code, out), (0, "o/r#1 https://example.com/c11\n"))
        self.assertNotIn("秘密の返事", self.path.read_text(encoding="utf-8"))

    def test_finds_comments_on_both_labels(self):
        """F07-1"""
        self.assertEqual(
            self.found(item(comment(11), labels=[("user:todo", 10)])), {"o/r#1": "https://example.com/c11"}
        )

    def test_ignores_comments_of_others(self):
        """F07-2: agents, the Dispatcher, bots, and other people."""
        for body in (
            "<!-- agent -->\n質問です",
            f"{MARK}:1 -->\n判断待ち",
            "作業の記録:\n- 済み",
            "人の作業: 値を見る",
        ):
            with self.subTest(body=body):
                self.assertEqual(self.found(item(comment(11, body))), {})
        self.assertEqual(self.found(item(comment(11, own=False))), {})

    def test_ignores_comments_from_before_the_label(self):
        """F07-2: they are no answer. A label that was taken off does not count, and the older of two does."""
        self.assertEqual(self.found(item(comment(9))), {})
        self.assertEqual(self.found(item(comment(9), labels=[("needs:user", 5), ("needs:user", 10)])), {})
        both = [("needs:user", 5), ("user:todo", 10)]
        self.assertEqual(list(self.found(item(comment(9), labels=both))), ["o/r#1"])
        self.assertEqual(self.found(item(comment(9), labels=both, now=["user:todo"])), {})

    def test_reports_a_comment_once(self):
        """F07-3: also after a new start. A later comment on the same issue is new."""
        answered = item(comment(11))
        self.run_main(rounds=[[answered]])
        self.run_main("--delivered", "o/r#1")
        code, out, _ = self.run_main(rounds=[[answered], [item(comment(11), comment(20))]])
        self.assertEqual((code, out), (0, "o/r#1 https://example.com/c20\n"))

    def test_finds_what_came_while_it_did_not_run(self):
        """F07-4: the file, and not the time of the start, decides. Without a file, it starts from now."""
        self.assertEqual(self.run_main(rounds=[[item(comment(11))]])[1], "o/r#1 https://example.com/c11\n")
        self.path.unlink()
        with mock.patch.object(watch_comments, "MAX_FAILURES", 1):
            code, out, _ = self.run_main(rounds=[[item(comment(11))], subprocess.TimeoutExpired("gh", 1)])
        self.assertEqual((code, out), (1, ""))

    def test_keeps_what_was_not_delivered(self):
        """F07-5: it is shown until its session was told, and does not end the next wait by itself."""
        self.run_main(rounds=[[item(comment(11))]])
        self.assertEqual(self.run_main("--pending")[1], "o/r#1 https://example.com/c11\n")
        _, out, _ = self.run_main(rounds=[[item(comment(11))], [item(comment(11)), item(comment(12), number=2)]])
        self.assertEqual(out, "o/r#1 https://example.com/c11\no/r#2 https://example.com/c12\n")
        self.assertEqual(self.run_main("--delivered", "o/r#1")[1], "o/r#2 https://example.com/c12\n")
        with self.assertRaises(SystemExit):
            self.run_main("--delivered", "o/r#1")

    def test_goes_on_after_a_failure(self):
        """F07-6: it says so without the text of the query, and stops only after many failures in a row."""
        error = subprocess.CalledProcessError(1, ["gh", "query"], stderr="TLS handshake timeout\n")
        code, out, err = self.run_main(rounds=[error, [item(comment(11))]])
        self.assertEqual((code, out), (0, "o/r#1 https://example.com/c11\n"))
        self.assertIn("TLS handshake timeout", err)
        self.assertNotIn("query", err)
        with mock.patch.object(watch_comments, "MAX_FAILURES", 2):
            self.assertEqual(self.run_main(rounds=[error, [], error, error])[0], 1)


if __name__ == "__main__":
    unittest.main()
