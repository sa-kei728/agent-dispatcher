#!/usr/bin/env python3
"""Stands in for Claude Code. What it does for an issue comes from behaviour.json next to this file."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SETTINGS = json.loads((Path(__file__).resolve().parent / "behaviour.json").read_text(encoding="utf-8"))


def out(**event):
    print(json.dumps(event), flush=True)


def main():  # noqa: C901  # one branch for each thing that a test can ask for
    if "--version" in sys.argv:
        print(f"{SETTINGS.get('version', '2.1.358')} (Claude Code)")
        return 0
    assert "-p" in sys.argv, "without it, the real one waits for input"
    notes = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "arguments"  # so that a resumed session knows its issue
    with open(notes, "a", encoding="utf-8") as file:
        file.write(json.dumps(sys.argv[1:]) + "\n")
    issue = re.search(r"Issue #(\d+)", notes.read_text(encoding="utf-8"))
    todo = SETTINGS.get(issue[1], {}) if issue else {}
    if isinstance(todo, list):  # one for each start
        started = len(notes.read_text(encoding="utf-8").splitlines())
        todo = todo[min(started, len(todo)) - 1]
    with open(Path(os.environ["CLAUDE_CONFIG_DIR"]) / "calls", "a", encoding="utf-8") as calls:
        calls.write("called\n")
    out(type="system", subtype="init", session_id=f"session-{issue[1] if issue else 0}")
    at = {"written_at": todo["written_at"]} if "written_at" in todo else {}
    if "usage" in todo:
        out(type="rate_limit_event", rate_limit_info={"status": "allowed", "unifiedWindows": todo["usage"]}, **at)
    if "rejected" in todo:
        out(type="rate_limit_event", rate_limit_info={"status": "rejected"} | todo["rejected"], **at)
    if "shell" not in todo and not todo.get("error"):  # like a Worker that does its task
        todo["shell"] = (
            f"echo {issue[1] if issue else 0} >> work.txt && git add work.txt && git commit --quiet --message=work"
        )
    if "shell" in todo:
        done = subprocess.run(["bash", "-c", todo["shell"]], capture_output=True, text=True)
        out(type="shell", stdout=done.stdout, stderr=done.stderr, code=done.returncode)
    if "eat_mb" in todo:
        kept = [b"x" * (1 << 20) for _ in range(todo["eat_mb"])]
        time.sleep(60)
        print(len(kept))
    time.sleep(todo.get("sleep", 0))
    go, deadline = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "go", time.monotonic() + 120
    while todo.get("wait") and not go.exists() and time.monotonic() < deadline:  # for let_end() of the test
        time.sleep(0.1)
    if todo.get("silent"):
        return 0
    error = todo.get("error")
    report = {
        "outcome": "done",
        "summary": "した",
        "pull_request": None,
        "questions": [],
        "unverified": [],
        "follow_ups": [],
    }
    result = {
        "type": "result",
        "subtype": "success",
        "is_error": bool(error),
        "result": error or "",
        "duration_ms": 1000,
    }
    result |= {"api_error_type": todo.get("error_type")} if error else {}
    if not todo.get("no_numbers"):
        result |= {
            "total_cost_usd": 0.5,
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 200, "output_tokens": 5},
        }
    if not error:
        result["structured_output"] = report | todo.get("report", {})
    out(**result, **at)
    return todo.get("exit", 1 if error else 0)


if __name__ == "__main__":
    sys.exit(main())
