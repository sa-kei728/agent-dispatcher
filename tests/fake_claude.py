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


def main():
    if "--version" in sys.argv:
        print(f"{SETTINGS.get('version', '2.1.358')} (Claude Code)")
        return 0
    prompt = sys.argv[sys.argv.index("-p") + 1]
    issue = re.search(r"Issue #(\d+)", prompt)
    todo = SETTINGS.get(issue[1], {}) if issue else {}
    with open(Path(os.environ["CLAUDE_CONFIG_DIR"]) / "calls", "a", encoding="utf-8") as calls:
        calls.write("called\n")
    out(type="system", subtype="init")
    if "usage" in todo:
        out(type="rate_limit_event", rate_limit_info={"unifiedWindows": todo["usage"]})
    if "shell" in todo:
        done = subprocess.run(["bash", "-c", todo["shell"]], capture_output=True, text=True)
        out(type="shell", stdout=done.stdout, stderr=done.stderr, code=done.returncode)
    if "eat_mb" in todo:
        kept = [b"x" * (1 << 20) for _ in range(todo["eat_mb"])]
        time.sleep(60)
        print(len(kept))
    time.sleep(todo.get("sleep", 0))
    if todo.get("silent"):
        return 0
    error = todo.get("error")
    report = {"outcome": "done", "summary": "した", "pull_request": None, "questions": [], "unverified": [], "follow_ups": []}
    result = {"type": "result", "subtype": "success", "is_error": bool(error), "result": error or "", "duration_ms": 1000}
    if not todo.get("no_numbers"):
        result |= {"total_cost_usd": 0.5, "usage": {"input_tokens": 10, "cache_read_input_tokens": 200, "output_tokens": 5}}
    if not error:
        result["structured_output"] = report | todo.get("report", {})
    out(**result)
    return todo.get("exit", 1 if error else 0)


if __name__ == "__main__":
    sys.exit(main())
