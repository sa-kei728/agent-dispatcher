"""Keep the state of each task in SQLite, and refuse changes of state that the design does not have."""

import contextlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE task (issue INTEGER PRIMARY KEY, state TEXT NOT NULL, reason TEXT NOT NULL, approved_at TEXT NOT NULL);
CREATE TABLE run (id INTEGER PRIMARY KEY, issue INTEGER NOT NULL REFERENCES task, started_at TEXT NOT NULL,
                  ended_at TEXT, result TEXT);
CREATE TABLE fact (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class State(StrEnum):
    RUNNING = "実行中"
    VERIFYING = "検証中"
    PUBLISHING = "公開中"
    REVIEW = "レビュー待ち"
    DECISION = "判断待ち"
    LIMITED = "利用制限待ち"
    FAILED = "失敗"
    STOPPED = "停止"
    UNKNOWN = "要確認"
    DONE = "完了"


S = State
MOVES = {  # the diagram in docs/architecture.md. None is a task without a record.
    None: {S.RUNNING, S.DECISION},
    S.RUNNING: {S.VERIFYING, S.DECISION, S.LIMITED, S.FAILED, S.STOPPED, S.UNKNOWN},
    S.VERIFYING: {S.PUBLISHING, S.FAILED, S.DECISION},
    S.PUBLISHING: {S.REVIEW, S.FAILED},
    S.LIMITED: {S.RUNNING},
    S.REVIEW: {S.DONE, S.STOPPED, S.RUNNING},
    S.DECISION: {S.RUNNING},
    S.FAILED: {S.RUNNING},
    S.STOPPED: {S.RUNNING},
    S.UNKNOWN: {S.RUNNING},
    S.DONE: set(),
}
AT_WORK = {S.RUNNING, S.VERIFYING, S.PUBLISHING}  # these use one of the places for Workers
NEW_APPROVAL_RESTARTS = {S.REVIEW, S.DECISION, S.FAILED, S.STOPPED}


@dataclass(frozen=True)
class Record:
    issue: int
    state: State
    reason: str
    approved_at: datetime  # the approval that the last run used


@dataclass(frozen=True)
class Run:
    id: int
    issue: int
    started_at: datetime


class StoreError(Exception):
    """The state cannot be read or changed."""


class Store:
    def __init__(self, path, read_only=False):
        """Open the state. With read_only, a missing file counts as an empty state and nothing is written."""
        self.db = None
        if read_only and not path.exists():
            return
        try:
            if not read_only:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            mode = "ro" if read_only else "rwc"
            self.db = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=5, isolation_level=None)
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not read_only:
                with self.change():
                    for statement in SCHEMA.split(";"):
                        self.db.execute(statement)
                    self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise StoreError(f"状態のファイルの版が違います({version}): {path}")
        except (OSError, sqlite3.Error) as error:
            raise StoreError(f"状態のファイルを使えません: {path}: {error}") from None

    def close(self):
        if self.db:
            self.db.close()

    @contextlib.contextmanager
    def change(self):
        """Apply all changes in the block, or none of them."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def rows(self, query, *values):
        return self.db.execute(query, values).fetchall() if self.db else []

    def records(self):
        """Return {issue number: Record}."""
        found = self.rows("SELECT issue, state, reason, approved_at FROM task")
        return {row[0]: Record(row[0], State(row[1]), row[2], datetime.fromisoformat(row[3])) for row in found}

    def _move(self, issue, state, reason, approved_at=None):
        record = self.records().get(issue)
        before = record.state if record else None
        if state not in MOVES[before]:
            raise StoreError(f"#{issue}: {before or '記録なし'}から{state}には変えられません")
        approved_at = approved_at or record.approved_at
        self.db.execute(
            "INSERT INTO task VALUES (?, ?, ?, ?) ON CONFLICT (issue) DO UPDATE "
            "SET state = excluded.state, reason = excluded.reason, approved_at = excluded.approved_at",
            (issue, state.value, reason, approved_at.isoformat()),
        )

    def move(self, issue, state, reason=""):
        with self.change():
            self._move(issue, state, reason)

    def start(self, issue, approved_at, now):
        """Record that a run starts, before it starts. Return the run."""
        with self.change():
            self._move(issue, State.RUNNING, "", approved_at)
            cursor = self.db.execute("INSERT INTO run (issue, started_at) VALUES (?, ?)", (issue, now.isoformat()))
        return Run(cursor.lastrowid, issue, now)

    def finish(self, run, state, reason, now, result):
        """Record the end of a run together with the next state of its task."""
        with self.change():
            self._move(run.issue, state, reason)
            self.db.execute(
                "UPDATE run SET ended_at = ?, result = ? WHERE id = ?",
                (now.isoformat(), json.dumps(result, ensure_ascii=False), run.id),
            )

    def open_runs(self):
        found = self.rows("SELECT id, issue, started_at FROM run WHERE ended_at IS NULL ORDER BY id")
        return [Run(row[0], row[1], datetime.fromisoformat(row[2])) for row in found]

    def results(self, issue):
        """Return (run ID, start, end, result) of each run of an issue, oldest first."""
        found = self.rows("SELECT id, started_at, ended_at, result FROM run WHERE issue = ? ORDER BY id", issue)
        return [(row[0], row[1], row[2], json.loads(row[3]) if row[3] else None) for row in found]

    def start_times(self):
        return [datetime.fromisoformat(row[0]) for row in self.rows("SELECT started_at FROM run ORDER BY id")]

    def fact(self, name, default=None):
        found = self.rows("SELECT value FROM fact WHERE name = ?", name)
        return json.loads(found[0][0]) if found else default

    def set_fact(self, name, value):
        self.db.execute("INSERT OR REPLACE INTO fact VALUES (?, ?)", (name, json.dumps(value)))
