"""The lock of a Dispatcher on its folder: it says that this Dispatcher runs, also to the other ones (F04, F02)."""

import fcntl
import time
from pathlib import Path
from typing import Self

FILE = "lock"
LOCK_SECONDS = 1  # how long to wait for commands that only look whether a Dispatcher runs


class Lock:
    """Only one Dispatcher at a time works on a repository."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.file = open(folder / FILE, "w", encoding="utf-8")  # stays open while the Dispatcher runs

    def _get(self, kind: int) -> bool:
        try:
            fcntl.flock(self.file, kind | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def take(self) -> bool:
        """Become the Dispatcher. A command that only looks holds the lock for a moment, so one refusal says nothing."""
        deadline = time.monotonic() + LOCK_SECONDS
        while not self._get(fcntl.LOCK_EX):
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
        return True

    def is_free(self) -> bool:
        """Tell whether no Dispatcher runs. Several commands can look at the same time."""
        return self._get(fcntl.LOCK_SH)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.file.close()
