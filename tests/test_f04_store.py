"""F04: the changes of state that the design allows."""

import re
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

import helpers  # noqa: F401  # finds the package

from agent_dispatcher.store import MOVES, State, Store, StoreError

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 1, 1, tzinfo=UTC)


class StoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "new/state.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)

    def test_the_diagram_and_the_code_allow_the_same_changes(self):
        text = (ROOT / "docs/architecture.md").read_text(encoding="utf-8")
        names = {name: State(label) for label, name in re.findall(r'state "(.+)" as (\w+)', text)} | {"[*]": None}
        arrows = re.findall(r"^  (\S+) --> (\w+): ", text, re.MULTILINE)
        self.assertEqual(set(names.values()), {None, *State})
        drawn = {(names[a], names[b]) for a, b in arrows}
        self.assertEqual(drawn, {(before, after) for before, targets in MOVES.items() for after in targets})

    def test_other_changes_are_refused_and_change_nothing(self):
        self.store.start(1, "題名", NOW, NOW)
        with self.assertRaisesRegex(StoreError, "#1は、もう動いています"):
            self.store.start(1, "題名", NOW, NOW)
        with self.assertRaisesRegex(StoreError, "#1: 実行中から完了"):
            self.store.move(1, State.DONE)
        with self.assertRaisesRegex(StoreError, "#2: 記録なしから失敗"):
            self.store.move(2, State.FAILED)
        self.assertEqual(self.store.records()[1].state, State.RUNNING)
        self.assertEqual(len(self.store.start_times()), 1)

    def test_a_file_of_a_newer_version_is_refused(self):
        self.store.close()
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version = 99")
        db.close()
        for read_only in (True, False):
            with self.assertRaisesRegex(StoreError, "版が違います"):
                Store(self.path, read_only)

    def test_f04_5_a_crash_before_the_tables_exist(self):
        empty = self.path.with_name("empty.db")
        empty.touch()
        for read_only in (True, False, True):
            store = Store(empty, read_only)
            self.assertEqual(store.records(), {})
            store.close()

    def test_only_the_owner_can_enter_the_folder(self):
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
