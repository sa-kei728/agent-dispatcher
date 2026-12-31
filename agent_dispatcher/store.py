"""Keep the state of each task in SQLite, and refuse changes of state that the design does not have."""

import contextlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, StrEnum

SCHEMA_VERSION = 2  # also goes up with a new state or kind of reason, which an older version cannot read
SCHEMA = """
CREATE TABLE task (issue INTEGER PRIMARY KEY, title TEXT NOT NULL, approved_at TEXT NOT NULL, pull INTEGER,
                   state TEXT NOT NULL, kind TEXT, reason TEXT NOT NULL, wake_at TEXT, attempts INTEGER NOT NULL, notice TEXT);
CREATE TABLE run (id INTEGER PRIMARY KEY, issue INTEGER NOT NULL, started_at TEXT NOT NULL,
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


class Kind(Enum):
    """Why a task does not go on by itself: the name, the state it leads to, and what the developer can do next."""

    TRANSIENT = "一時的な障害", S.FAILED, "原因がなくなってから`retry`する"
    VERIFY = "検証の失敗", S.FAILED, "`logs`で出力を見る。Issueを直して許可し直すか、`retry`する"
    TIME = "時間切れ", S.FAILED, "Issueを分けて許可し直すか、設定の`task_minutes`を変えて`retry`する"
    MEMORY = "メモリ不足", S.FAILED, "Issueを分けて許可し直すか、設定の`memory_gb`を変えて`retry`する"
    REPORTED = "Workerの失敗の報告", S.FAILED, "理由を読み、Issueを直して許可し直す"
    CHANGES = "変更の不備", S.FAILED, "作業領域を見て、`retry`するか`discard`する"
    AUTH = "認証エラー", S.FAILED, "Claudeのトークンを置き直して`resume`し、`retry`する"
    OTHER = "そのほかの失敗", S.FAILED, "`status`と`logs`で理由を見て、直してから`retry`する"
    QUESTION = "開発者の判断が必要", S.DECISION, "コメントか本文で答え、`agent:ready`を付け直す"
    CRITERIA = "受け入れ条件がない", S.DECISION, "本文に受け入れ条件を書き、`agent:ready`を付け直す"
    SECRET = "秘密らしい文字列", S.DECISION, "作業領域で場所を確かめ、直し方をコメントに書いて、`agent:ready`を付け直す"
    LIMIT = "Claudeの利用制限", S.LIMITED, "解除を待つ。すぐに続けるなら`resume`する"
    LOST = "終わり方が分からない", S.UNKNOWN, "作業領域とPRを見て、`retry`するか`discard`する"
    FOREIGN = "記録のないブランチかPRがある", S.UNKNOWN, "ブランチとPRを見て、続きから始めるなら`retry`する"
    CANCELLED = "停止の操作", S.STOPPED, "`retry`するか`discard`する"
    REVOKED = "許可の取り消し", S.STOPPED, "続けるなら`agent:ready`を付け直す。やめるなら`discard`する"
    CLOSED = "PRがマージされずに閉じられた", S.STOPPED, "やり直すなら、理由をコメントに書いて`agent:ready`を付け直す"

    def __init__(self, label, state, next_step):
        self.label, self.state, self.next_step = label, state, next_step


MOVES = {  # the diagram in docs/architecture.md. None is a task without a record.
    None: {S.RUNNING, S.DECISION, S.UNKNOWN},
    S.RUNNING: {S.RUNNING, S.VERIFYING, S.DECISION, S.LIMITED, S.FAILED, S.STOPPED, S.UNKNOWN},
    S.VERIFYING: {S.PUBLISHING, S.FAILED, S.DECISION, S.STOPPED},
    S.PUBLISHING: {S.PUBLISHING, S.VERIFYING, S.REVIEW, S.FAILED},
    S.LIMITED: {S.RUNNING, S.STOPPED},
    S.REVIEW: {S.DONE, S.STOPPED, S.RUNNING},
    S.DECISION: {S.RUNNING, S.DECISION, S.DONE, S.STOPPED},
    S.FAILED: {S.RUNNING, S.DECISION, S.DONE, S.STOPPED},
    S.STOPPED: {S.RUNNING, S.DECISION, S.DONE},
    S.UNKNOWN: {S.RUNNING, S.DONE, S.STOPPED},
    S.DONE: set(),
}
AT_WORK = {S.RUNNING, S.VERIFYING, S.PUBLISHING}  # these use one of the places for Workers
NEW_APPROVAL_RESTARTS = {S.REVIEW, S.DECISION, S.FAILED, S.STOPPED}
NOTICED = {S.DECISION, S.FAILED, S.UNKNOWN}  # the issue gets a comment


@dataclass(frozen=True)
class Record:
    issue: int
    title: str
    approved_at: datetime  # the approval that the last run used
    pull: int | None  # the number of the pull request
    state: State
    kind: Kind | None
    reason: str
    wake_at: datetime | None  # goes on by itself from this time on
    attempts: int  # how often a transient failure was tried again
    notice: str | None  # a comment that is still to be written. The text makes the comment recognizable.

    @property
    def active(self):
        """Something of this task runs now, or will at once."""
        return self.state in AT_WORK and not self.wake_at


@dataclass(frozen=True)
class Run:
    id: int
    issue: int
    started_at: datetime
    result: dict


class StoreError(Exception):
    """The state cannot be read or changed."""


def moment(value):
    return datetime.fromisoformat(value) if value else None


class Store:
    def __init__(self, path, read_only=False):
        """Open the state. With read_only, a missing or empty file counts as an empty state and nothing is written."""
        self.db = None
        if read_only and not path.exists():
            return
        try:
            if not read_only:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Not "ro": after a crash in the middle of a change, SQLite must be able to take that change back.
            mode = "rw" if read_only else "rwc"
            self.db = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=5, isolation_level=None)
            if read_only:
                self.db.execute("PRAGMA query_only = ON")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not read_only:
                with self.change():
                    for statement in SCHEMA.split(";"):
                        self.db.execute(statement)
                    self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version == 0:  # a crash before the tables were made
                self.close()
                self.db = None
            elif version != SCHEMA_VERSION:
                raise StoreError(
                    f"状態のファイルの形式は{version}で、このバージョンが対応する形式は{SCHEMA_VERSION}です: {path}"
                )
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
        found = self.rows(
            "SELECT issue, title, approved_at, pull, state, kind, reason, wake_at, attempts, notice FROM task"
        )
        return {
            row[0]: Record(*row[:2], moment(row[2]), row[3], State(row[4]), Kind[row[5]] if row[5] else None, row[6],
                           moment(row[7]), *row[8:])
            for row in found
        }  # fmt: skip

    def _move(self, issue, state, kind=None, reason="", wake_at=None, attempts=0):
        record = self.records().get(issue)
        before = record.state if record else None
        if state not in MOVES[before]:
            raise StoreError(f"#{issue}: {before or '記録なし'}から{state}には変えられません")
        self.db.execute(
            "UPDATE task SET state = ?, kind = ?, reason = ?, wake_at = ?, attempts = ?, notice = ? WHERE issue = ?",
            (state.value, kind and kind.name, reason, wake_at and wake_at.isoformat(), attempts,
             datetime.now(UTC).isoformat() if state in NOTICED else None, issue),
        )  # fmt: skip

    def _approve(self, issue, title, approved_at, state):
        if issue not in self.records():
            if state not in MOVES[None]:
                raise StoreError(f"#{issue}: 記録なしから{state}には変えられません")
            self.db.execute(
                "INSERT INTO task VALUES (?, ?, ?, NULL, ?, NULL, '', NULL, 0, NULL)", (issue, title, "", state.value)
            )
        self.db.execute(
            "UPDATE task SET title = ?, approved_at = ? WHERE issue = ?", (title, approved_at.isoformat(), issue)
        )

    def move(self, issue, state, kind=None, reason="", wake_at=None, attempts=0):
        with self.change():
            self._move(issue, state, kind, reason, wake_at, attempts)

    def end(self, issue, kind, reason=""):
        """Move a task to the state that a kind of reason leads to."""
        self.move(issue, kind.state, kind, reason)

    def refuse(self, issue, title, approved_at, kind, reason=""):
        """Record that an approved task cannot start until the developer does something."""
        with self.change():
            if issue in self.records():
                self._approve(issue, title, approved_at, kind.state)
                self._move(issue, kind.state, kind, reason)
            else:
                self._approve(issue, title, approved_at, kind.state)
                self.db.execute("UPDATE task SET kind = ?, reason = ?, notice = ? WHERE issue = ?",
                                (kind.name, reason, datetime.now(UTC).isoformat(), issue))  # fmt: skip

    def start(self, issue, title, approved_at, now):
        """Record that a run starts, before it starts. Return the run."""
        with self.change():
            record = self.records().get(issue)
            if record and record.active:
                raise StoreError(f"#{issue}は、もう動いています")
            self._approve(issue, title, approved_at, State.RUNNING)
            self._move(
                issue, State.RUNNING, attempts=record.attempts if record and record.state is State.RUNNING else 0
            )
            cursor = self.db.execute("INSERT INTO run (issue, started_at) VALUES (?, ?)", (issue, now.isoformat()))
        return Run(cursor.lastrowid, issue, now, {})

    def retry(self, issue, now):
        """Let a task that stopped start again without a new approval."""
        with self.change():
            record = self.records().get(issue)
            if not record or record.state not in (State.FAILED, State.STOPPED, State.UNKNOWN):
                raise StoreError(f"#{issue}は{record.state if record else '記録がない'}ので、retryできません")
            self.db.execute("UPDATE task SET wake_at = ? WHERE issue = ?", (now.isoformat(), issue))

    def discard(self, issue):
        """Forget a task. Its runs stay, because they count for the limit of starts in a day."""
        with self.change():
            record = self.records().get(issue)
            if not record or record.active:
                raise StoreError(f"#{issue}は{f'{record.state}な' if record else '記録がない'}ので、discardできません")
            self.db.execute("DELETE FROM task WHERE issue = ?", (issue,))

    def finish(self, run, now, result, state, kind=None, reason="", wake_at=None, attempts=0):
        """Record the end of a run together with the next state of its task."""
        with self.change():
            self._move(run.issue, state, kind, reason, wake_at, attempts)
            self.db.execute(
                "UPDATE run SET ended_at = ?, result = ? WHERE id = ?",
                (now.isoformat(), json.dumps(result, ensure_ascii=False), run.id),
            )

    def note(self, run, **values):
        """Add to the result of a run. Return the run with the new result."""
        result = run.result | values
        self.db.execute("UPDATE run SET result = ? WHERE id = ?", (json.dumps(result, ensure_ascii=False), run.id))
        return Run(run.id, run.issue, run.started_at, result)

    def set_pull(self, issue, number):
        self.db.execute("UPDATE task SET pull = ? WHERE issue = ?", (number, issue))

    def noticed(self, record):
        """The comment is written. A newer one stays."""
        self.db.execute("UPDATE task SET notice = NULL WHERE issue = ? AND notice = ?", (record.issue, record.notice))

    def _runs(self, where, *values):
        found = self.rows(f"SELECT id, issue, started_at, result FROM run WHERE {where}", *values)
        return [Run(row[0], row[1], moment(row[2]), json.loads(row[3]) if row[3] else {}) for row in found]

    def open_runs(self):
        return self._runs("ended_at IS NULL ORDER BY id")

    def last_run(self, issue):
        return next(iter(self._runs("issue = ? ORDER BY id DESC LIMIT 1", issue)), None)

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
