#!/usr/bin/env python3
"""Run the tests at the same time, each in a process of its own. Names of files, classes, or tests limit it to those.

Many tests wait for a Worker, so this takes minutes less than unittest does. JOBS sets how many run at once.
"""

import os
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent / "tests"
TIMEOUT = 300


def names_in(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from names_in(item)
        else:
            yield item.id()


def run(name):
    started = time.monotonic()
    try:
        done = subprocess.run([sys.executable, "-W", "error::ResourceWarning", "-m", "unittest", name], cwd=TESTS, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=TIMEOUT)  # fmt: skip
        code, output = done.returncode, done.stdout
    except subprocess.TimeoutExpired:
        code, output = 1, f"not ended after {TIMEOUT} s"
    result = "FAILED" if code else "skipped" if "skipped=" in output else "ok"
    print(f"{result:7} {time.monotonic() - started:5.1f} s  {name}", flush=True)
    return result, name, output


def main():
    sys.path.insert(0, str(TESTS))
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromNames(sys.argv[1:]) if sys.argv[1:] else loader.discover(str(TESTS))
    names = sorted(set(names_in(suite)))
    started = time.monotonic()
    with ThreadPoolExecutor(int(os.environ.get("JOBS", min(8, os.cpu_count() or 1)))) as pool:
        results = list(pool.map(run, names))
    failed = [item for item in results if item[0] == "FAILED"]
    for _, name, output in failed:
        print(f"\n===== {name}\n{output}")
    skipped = sum(result == "skipped" for result, _, _ in results)
    print(f"\n{len(results)} tests in {time.monotonic() - started:.0f} s: {len(failed)} failed, {skipped} skipped")
    return 1 if failed or not results else 0


if __name__ == "__main__":
    sys.exit(main())
