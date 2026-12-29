#!/usr/bin/env python3
"""Check the Python code, as docs/rules.md says under "Maintenance of the code".

Usage: check_code.py [--update], with a Python that has the packages of scripts/requirements.txt

--update writes scripts/type_errors.json again, after errors in the types are gone. Do not use it to accept a new error.
"""

import json
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# {file: {kind of error: how many}}, from before there was this check. A file may have neither more nor fewer.
KNOWN = ROOT / "scripts/type_errors.json"

type Counts = dict[str, dict[str, int]]


def main(arguments: list[str]) -> int:
    if arguments not in ([], ["--update"]):
        sys.exit(__doc__)
    errors = type_errors()
    if arguments:
        KNOWN.write_text(json.dumps(count(errors), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    problems = compare(errors, json.loads(KNOWN.read_text(encoding="utf-8")))
    print("\n".join(problems) or "Types: OK", flush=True)
    # Not a generator: every check runs, also after one has failed.
    others = [passes("Lint", "check", "."), passes("Format", "format", "--diff", ".")]
    return 0 if not problems and all(others) else 1


def type_errors() -> list[dict[str, str]]:
    """Return what mypy reports, with the file as it is in KNOWN."""
    answer = subprocess.run(
        [sys.executable, "-m", "mypy", "--output", "json"], cwd=ROOT, capture_output=True, encoding="utf-8"
    )
    found = [json.loads(line) for line in answer.stdout.splitlines() if line.startswith("{")]
    # 1 also stands for a missing package, and then there is nothing to count.
    if answer.returncode not in (0, 1) or (answer.returncode and not found):
        sys.exit(answer.stdout + answer.stderr)
    return [{**error, "file": Path(error["file"]).as_posix()} for error in found if error["severity"] == "error"]


def count(errors: Iterable[dict[str, str]]) -> Counts:
    counts: Counts = {}
    for (file, code), number in Counter((error["file"], error["code"]) for error in errors).items():
        counts.setdefault(file, {})[code] = number
    return counts


def compare(errors: list[dict[str, str]], known: Counts) -> list[str]:
    """Return a problem for each kind of error that a file has more or less often than known says."""
    now = count(errors)
    problems = []
    for file, code in sorted({(file, code) for counts in (now, known) for file in counts for code in counts[file]}):
        number, before = (counts.get(file, {}).get(code, 0) for counts in (now, known))
        if number > before:
            problems.append(f"{file}: {number} errors [{code}], known: {before}. The new one is among these:")
            problems += [
                f"  {file}:{error['line']}: {error['message']}"
                for error in errors
                if (error["file"], error["code"]) == (file, code)
            ]
        elif number < before:
            problems.append(f"{file}: only {number} of {before} errors [{code}] are left. Run this with --update.")
    return problems


def passes(name: str, *arguments: str) -> bool:
    ok = subprocess.run([sys.executable, "-m", "ruff", *arguments], cwd=ROOT).returncode == 0
    print(f"{name}: {'OK' if ok else 'failed'}", flush=True)
    return ok


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
