"""The files that a Dispatcher keeps, and the output for programs, stay readable: see docs/decisions/D-125.md.

A sample of a released format never changes. A new number gets a new sample, and the old one stays."""

import contextlib
import json
import os
import re
import sqlite3
import unittest
from pathlib import Path

from helpers import CONFIG, CommandTest

from agent_dispatcher import cli, config, shared, store
from agent_dispatcher.store import Kind, State, Store

SAMPLES = Path(__file__).parent / "samples"
CURRENT = {
    "state": store.SCHEMA_VERSION,
    "shared": shared.FORMAT,
    "plan": cli.PLAN_FORMAT,
    "status": cli.STATUS_FORMAT,
}
FOR_PEOPLE = {"next"}  # text that may change without a new number


def sample(name: str) -> str:
    return (SAMPLES / name).read_text(encoding="utf-8")


def tables(path: Path) -> list[tuple[str, str]]:
    with contextlib.closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name").fetchall()


def lost(old: object, new: object, values: bool, where: str = "") -> list[str]:
    """Return what a program that knows the old output misses in the new one. New fields are fine."""
    if isinstance(old, dict) and isinstance(new, dict):
        missing = [f"{where}.{name}" for name in old if name not in new]
        kept = [name for name in old if name in new and name not in FOR_PEOPLE]
        return missing + [line for name in kept for line in lost(old[name], new[name], values, f"{where}.{name}")]
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        pairs = enumerate(zip(old, new, strict=True))
        return [line for place, (one, two) in pairs for line in lost(one, two, values, f"{where}[{place}]")]
    same = old == new if values else type(old) is type(new)
    return [] if same else [f"{where}: {old!r} -> {new!r}"]


class FormatTest(CommandTest):
    config = 'repository = "owner/sample"\napprovers = ["boss"]\n'

    def setUp(self) -> None:
        super().setUp()
        self.loaded = config.load(self.folder / "target.toml")
        self.state_file = self.loaded.state_dir / "state.db"
        self.shared_file = self.loaded.state_dir.parent / shared.FILE
        self.state_file.parent.mkdir(parents=True)

    def put(self, name: str, path: Path) -> None:
        """Make the file of a sample, as an older Dispatcher left it."""
        path.unlink(missing_ok=True)
        token_file = os.path.realpath(self.loaded.claude_token_file)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.executescript(sample(name).replace("<claude_token_file>", token_file))

    def test_every_current_format_has_a_sample_with_its_number(self) -> None:
        for name, number in CURRENT.items():
            ending = "sql" if name in ("state", "shared") else "json"
            self.assertTrue((SAMPLES / f"{name}-{number}.{ending}").exists(), f"{name}-{number}.{ending}")
        for path in SAMPLES.iterdir():
            number = int(path.stem.rpartition("-")[2])
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".json":
                self.assertEqual(json.loads(text)["format"], number, path.name)
            else:
                self.assertEqual(re.findall(r"PRAGMA user_version = (\d+);", text), [str(number)], path.name)

    def test_a_new_file_has_the_tables_of_the_sample(self) -> None:
        kept = self.store_at(self.state_file)
        shared.Shared(self.loaded, kept).forget([shared.STOP])
        for name, path in (("state", self.state_file), ("shared", self.shared_file)):
            found = tables(path)
            self.put(f"{name}-{CURRENT[name]}.sql", path)
            self.assertEqual(found, tables(path), f"{name}: 表を変えたら、形式の番号を上げて見本を加える")

    def test_the_sample_has_every_state_and_kind(self) -> None:
        self.put(f"state-{store.SCHEMA_VERSION}.sql", self.state_file)
        records = self.store_at(self.state_file).records().values()
        self.assertEqual({record.state for record in records}, set(State), "状態を変えたら、形式の番号を上げる")
        self.assertEqual({record.kind for record in records} - {None}, set(Kind), "区分を変えたら、形式の番号を上げる")

    def store_at(self, path: Path, read_only: bool = False) -> Store:
        opened = Store(path, read_only=read_only)
        self.addCleanup(opened.close)
        return opened

    def test_every_sample_can_be_read_and_written(self) -> None:
        for path in sorted(SAMPLES.glob("state-*.sql")):
            for read_only in (True, False):
                with self.subTest(path.name, read_only=read_only):
                    self.put(path.name, self.state_file)
                    opened = self.store_at(self.state_file, read_only)
                    self.assertTrue(opened.records())
                    self.assertTrue(opened.results(1))
                    if not read_only:
                        opened.discard(1)
                        self.assertNotIn(1, opened.records())
        for path in sorted(SAMPLES.glob("shared-*.sql")):
            with self.subTest(path.name):
                self.put(path.name, self.shared_file)
                record = shared.Shared(self.loaded, self.store_at(self.state_file))
                known = record.known()
                self.assertEqual((set(known.usage), known.problem), (set(shared.WINDOWS), None))
                self.assertIsNotNone(known.hold)
                record.forget([shared.STOP])
                self.assertIsNone(record.known().hold)

    def test_status_keeps_what_programs_read(self) -> None:
        self.put(f"state-{store.SCHEMA_VERSION}.sql", self.state_file)
        self.put(f"shared-{shared.FORMAT}.sql", self.shared_file)
        code, out, err = self.command("status", "--json")
        self.assertEqual((code, err), (0, ""))
        old = json.loads(sample(f"status-{cli.STATUS_FORMAT}.json"))
        self.assertEqual(lost(old, json.loads(out), values=True), [])

    def test_plan_keeps_what_programs_read(self) -> None:
        self.write_config(CONFIG + "[limits]\nworkers = 1\n")
        self.github.add(1)
        self.github.add(2)
        self.github.add(3, body="")
        self.tell(shared.FIVE_HOURS, 10, 1799139600)
        code, out, err = self.command("plan", "--json")
        self.assertEqual((code, err), (0, ""))
        old = json.loads(sample(f"plan-{cli.PLAN_FORMAT}.json"))
        self.assertEqual(lost(old, json.loads(out), values=False), [])

    def test_a_missing_or_changed_field_is_found(self) -> None:
        old = {"a": 1, "b": [{"c": "x"}], "next": "read"}
        self.assertEqual(lost(old, {"a": 1, "b": [{"c": "x"}], "next": "look", "new": 1}, values=True), [])
        self.assertEqual(lost(old, {"a": 2, "b": [{}], "next": ""}, values=True), [".a: 1 -> 2", ".b[0].c"])
        self.assertEqual(lost(old, {"a": "2", "b": [{"c": "y"}], "next": ""}, values=False), [".a: 1 -> '2'"])


if __name__ == "__main__":
    unittest.main()
