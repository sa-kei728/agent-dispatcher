"""Keep the memory of all Workers of this PC under one limit (F02). See docs/decisions/D-44.md.

Each Dispatcher writes one row into the shared file: the memory of its tasks at work, and since when it waits for more.
Adding up and writing are one transaction, so two Dispatchers cannot use the same free memory."""

import contextlib
import re
import sqlite3
import subprocess
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from agent_dispatcher.config import Config
from agent_dispatcher.lock import FILE as LOCK
from agent_dispatcher.lock import Lock
from agent_dispatcher.shared import Shared, SharedError
from agent_dispatcher.tasks import Room
from agent_dispatcher.worker import systemctl

UNITS = "agent-dispatcher-*-issue-*.service"
UNIT = re.compile(r"agent-dispatcher-(.+)-issue-(\d+)\.service")
ENDED = {"inactive", "failed"}
ROUNDS = 3  # a place in the queue holds for this many times check_seconds after the Dispatcher last asked


@dataclass(frozen=True)
class Own:
    """What the row of this Dispatcher says. held has the GiB of each issue at work."""

    held: dict[int, int] = field(default_factory=dict)
    since: datetime | None = None
    until: datetime | None = None


@dataclass(frozen=True)
class Row:
    used: int
    since: datetime | None
    until: datetime | None


def workers_alive() -> dict[str, dict[int, int]]:
    """Return the GiB of each issue that has a running unit, for each Dispatcher, also for one that was killed."""
    found: dict[str, dict[int, int]] = {}
    try:
        done = systemctl("show", UNITS, "--property=Id,ActiveState,MemoryMax")
        if done.returncode:
            raise OSError(done.stderr.strip() or f"systemctl: {done.returncode}")
        for block in done.stdout.split("\n\n"):
            values = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            unit = UNIT.fullmatch(values.get("Id", ""))
            if unit and values["ActiveState"] not in ENDED:
                found.setdefault(unit[1], {})[int(unit[2])] = int(values["MemoryMax"]) // 2**30
    except (OSError, subprocess.SubprocessError, KeyError, ValueError) as error:
        raise SharedError(f"動いているWorkerのメモリを調べられない: {error}") from None
    return found


class Memory:
    def __init__(self, config: Config, limit_gb: int, shared: Shared) -> None:
        self.shared, self.limit = shared, limit_gb
        self.name, self.gb = config.state_dir.name, config.limits.memory_gb
        self.patience = timedelta(seconds=ROUNDS * config.limits.check_seconds)
        self.own = Own()
        self.begun = False  # whether own has the Workers that ran before this Dispatcher
        self.written: Own | None = None  # what the row says, or None when that is not known

    def holds(self, issue: int) -> bool:
        return issue in self.own.held

    def begin(self) -> None:
        """Take over the Workers that a killed Dispatcher left. Until the row is there, no Dispatcher starts a task."""
        with contextlib.suppress(SharedError):  # ask tries again, and tells the reason
            self._take_over()
        self._save()

    def _take_over(self) -> None:
        if not self.begun:
            self.own = Own(held=workers_alive().get(self.name, {}))
            self.begun = True

    def ask(self, issue: int, at_work: bool = False) -> str | None:
        """Take the memory for a task, or take a place in the queue and return why the task has to wait.

        A task that is already at work goes on when nobody knows how much is in use. Only new ones wait then."""
        now = datetime.now(UTC)
        try:
            self._take_over()
            if self.holds(issue):
                return None
            with self.shared.opened(write=True) as db:
                assert db
                since = self.own.since or now
                room = self._room(db, now, since, sum(self.own.held.values()))
                why = None if at_work and room.problem else room.refuses(self.gb)
                if why:
                    new = replace(self.own, since=since, until=now + self.patience)
                else:
                    new = Own(held=self.own.held | {issue: self.gb})
                self._write(db, new)
        except SharedError as error:
            if not (at_work and self.begun):
                return str(error)
            self.own = replace(self.own, held=self.own.held | {issue: self.gb})  # _save writes it later
            return None
        self.own = self.written = new
        return why

    def sync(self, active: Collection[int]) -> None:
        """Give back the memory of the tasks that are no longer at work."""
        self.own = replace(self.own, held={issue: gb for issue, gb in self.own.held.items() if issue in active})
        self._save()

    def leave(self) -> None:
        """Give up the place in the queue, because no task waits for memory now."""
        self.own = Own(held=self.own.held)
        self._save()

    def look(self) -> Room:
        """Tell the same as a Dispatcher would find, without a change. This is for the commands."""
        now = datetime.now(UTC)
        try:
            with self.shared.opened(write=False) as db:
                row = _rows(db).get(self.name)
                return self._room(db, now, row and row.since or now, None)
        except SharedError as error:
            return Room(self.limit, None, problem=str(error))

    def _save(self) -> None:
        """Write the row when it differs. When that fails, the next call tries again."""
        if not self.begun or self.own == self.written:
            return
        self.written = None
        try:
            with self.shared.opened(write=True) as db:
                assert db
                self._write(db, self.own)
        except SharedError:
            return
        self.written = self.own

    def _write(self, db: sqlite3.Connection, own: Own) -> None:
        times = (at.isoformat() if at else None for at in (own.since, own.until))
        db.execute("INSERT OR REPLACE INTO memory VALUES (?, ?, ?, ?)", (self.name, sum(own.held.values()), *times))

    def _room(self, db: sqlite3.Connection | None, now: datetime, since: datetime, held: int | None) -> Room:
        """Add up what all Dispatchers use. held is what this one uses, or None to count it like the others."""
        rows, alive = _rows(db), workers_alive()
        used, waiting = held or 0, []
        for name, runs in self._dispatchers():
            if held is not None and name == self.name:
                continue
            if not runs:
                used += sum(alive.get(name, {}).values())
            elif name not in rows:
                return Room(self.limit, None, problem=_unknown(name))
            else:
                used += rows[name].used
                place = rows[name]
                if place.since and place.until and place.until > now:
                    waiting.append((place.since, name))
        first = min([*waiting, (since, self.name)])[1]
        return Room(self.limit, used, None if first == self.name else _repository(first))

    def _dispatchers(self) -> Iterator[tuple[str, bool]]:
        """Give each Dispatcher that ever ran on this PC, and whether it runs now."""
        for path in sorted(self.shared.path.parent.glob(f"*/{LOCK}")):
            with Lock(path.parent) as lock:
                yield path.parent.name, not lock.is_free()


def _rows(db: sqlite3.Connection | None) -> dict[str, Row]:
    rows = db.execute("SELECT dispatcher, used_gb, waiting_since, waiting_until FROM memory") if db else ()
    return {name: Row(used, *(at and datetime.fromisoformat(at) for at in times)) for name, used, *times in rows}


def _repository(name: str) -> str:
    return name.replace("--", "/", 1)


def _unknown(name: str) -> str:
    return (
        f"使うメモリを記録していないDispatcherが動いている: {_repository(name)}。"
        "直し方: すべてのDispatcherを、同じ新しいバージョンに更新する"
    )
