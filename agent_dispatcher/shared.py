"""Share what Claude told about its limits with every Dispatcher that uses the same token file (F06).

Each row is the newest known value of one window or of the stop. A resume writes a row without a value, so what was told
before it is older and never comes back."""

import contextlib
import json
import os
import sqlite3
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, NamedTuple

from agent_dispatcher.config import Config
from agent_dispatcher.store import Store, StoreError

FILE = "shared.db"
FORMAT = 1
TABLE = """
CREATE TABLE latest (token_file TEXT, name TEXT, value TEXT NOT NULL, recorded_at TEXT NOT NULL, recorded_by TEXT NOT NULL,
                     PRIMARY KEY (token_file, name))
"""
WAIT_SECONDS = 5  # for another process that uses the file
FIVE_HOURS, WEEK, STOP = "5時間枠", "週の枠", "停止"
WINDOWS = (FIVE_HOURS, WEEK)
WAITING = "unshared"  # the fact in state.db that holds what is not in the shared file yet

BUSY = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
BROKEN = {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR}


class Told(NamedTuple):
    """One value from the output of a Worker. The time is a text, so that JSON can hold it."""

    name: str
    value: dict[str, Any] | None
    at: str


@dataclass(frozen=True)
class Known:
    """What a Dispatcher knows about the limits. With a problem it must not start a Worker."""

    usage: dict[str, dict[str, Any]] = field(default_factory=dict)
    hold: dict[str, Any] | None = None
    problem: str | None = None


class SharedError(StoreError):
    """The shared file cannot be read or written. The message says why, where it is, and how to repair it."""


class Shared:
    def __init__(self, config: Config, store: Store) -> None:
        self.path = config.state_dir.parent / FILE
        self.token_file = os.path.realpath(config.claude_token_file)
        self.repository, self.store = config.repository, store

    def keep(self, told: Iterable[Told]) -> None:
        """Save values in state.db, from where send() takes them. A crash in between loses nothing."""
        if told := list(told):
            before = self.store.fact(WAITING) or {"told": []}
            problem = f"{self.path}にまだ書いていない値がある。次の確認で書く"
            self.store.set_fact(WAITING, {"told": before["told"] + told, "problem": problem})

    def send(self) -> None:
        """Write the kept values. When that fails, they stay for the next time."""
        waiting = self.store.fact(WAITING)
        if not waiting:
            return
        try:
            self._write(Told(*item) for item in waiting["told"])
        except SharedError as error:
            self.store.set_fact(WAITING, waiting | {"problem": str(error)})
        else:
            self.store.set_fact(WAITING, None)

    def forget(self, names: Iterable[str]) -> None:
        """Forget values for all Dispatchers. What was told before now is not used any more, even when it is written later."""
        now = datetime.now(UTC).isoformat()
        self._write(Told(name, None, now) for name in names)

    def known(self) -> Known:
        waiting = self.store.fact(WAITING)
        try:
            found = self._read()
        except SharedError as error:
            return Known(problem=str(error))
        return replace(found, problem=waiting["problem"]) if waiting else found

    def _read(self) -> Known:
        with self._opened(write=False) as db:
            query = "SELECT name, value, recorded_at, recorded_by FROM latest WHERE token_file = ?"
            rows = db.execute(query, (self.token_file,)).fetchall() if db else []
            sources = {name: {"recorded_at": at, "recorded_by": by} for name, _, at, by in rows}
            values = {name: json.loads(value) for name, value, _, _ in rows}
            found = {name: value | sources[name] for name, value in values.items() if value is not None}
        return Known({name: found[name] for name in WINDOWS if name in found}, found.get(STOP))

    def _write(self, told: Iterable[Told]) -> None:
        with self._opened(write=True) as db:
            now = datetime.now(UTC)
            for name, value, at in told:
                at = min(datetime.fromisoformat(at), now)
                kept = db.execute(
                    "SELECT recorded_at FROM latest WHERE token_file = ? AND name = ?", (self.token_file, name)
                ).fetchone()
                if (
                    kept and at <= datetime.fromisoformat(kept[0]) <= now
                ):  # a time in the future says nothing: the clock was wrong
                    continue
                row = (self.token_file, name, json.dumps(value, ensure_ascii=False), at.isoformat(), self.repository)
                db.execute("INSERT OR REPLACE INTO latest VALUES (?, ?, ?, ?, ?)", row)

    @contextlib.contextmanager
    def _opened(self, write: bool) -> Iterator[sqlite3.Connection | None]:
        """Open the file for one transaction, or give None when nothing was ever written. It never stays open, so that the user
        can move a broken file away while the Dispatchers run."""
        try:
            if write:
                self.path.touch(mode=0o600)
            elif not self.path.exists():
                yield None
                return
            # Not "ro" for reading: after a crash in the middle of a change, SQLite must be able to take that change back.
            with contextlib.closing(
                sqlite3.connect(f"{self.path.as_uri()}?mode=rw", uri=True, timeout=WAIT_SECONDS, isolation_level=None)
            ) as db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                empty = self._is_empty(db)
                if write and empty:
                    db.execute(TABLE)
                    db.execute(f"PRAGMA user_version = {FORMAT}")
                yield db if write or not empty else None
                db.execute("COMMIT")
        except (OSError, sqlite3.Error, ValueError, TypeError) as error:
            raise self._error(str(error), repair(error)) from None

    def _is_empty(self, db: sqlite3.Connection) -> bool:
        found = db.execute("PRAGMA user_version").fetchone()[0]
        if found not in (0, FORMAT):
            raise self._error(
                f"ファイルの形式は{found}で、このバージョンが対応する形式は{FORMAT}",
                "すべてのDispatcherを、同じ新しいバージョンに更新する",
            )
        return found == 0

    def _error(self, reason: str, how: str) -> SharedError:
        return SharedError(f"利用枠の共有の記録を使えない: {self.path}: {reason}。直し方: {how}")


def repair(error: Exception) -> str:
    code = getattr(error, "sqlite_errorcode", None)
    kind = code & 0xFF if code is not None else None  # the rest of the bits only tell more about the same kind
    if kind in BUSY:
        return "このファイルを開いているほかのプログラムが終わるのを待つか、終わらせる"
    if kind in BROKEN or isinstance(error, (ValueError, TypeError)):
        return "ファイルを別の場所に移す。値がないものとして始まる"
    return "ファイルとフォルダーの権限と、ディスクの空きを確かめる"
