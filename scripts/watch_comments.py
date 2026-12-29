#!/usr/bin/env python3
"""Wait until the user comments on an issue or pull request that waits for them, print where, and exit.

Usage: watch_comments.py                          wait for new comments
       watch_comments.py --pending                print the comments that no session has been told about yet
       watch_comments.py --delivered OWNER/REPO#1 ...  forget those, after their sessions were told

It uses the account of `gh`, for all repositories of that account. It never prints the text of a comment.
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

STATE = Path(__file__).resolve().parent.parent / ".comment-watch.json"
LABELS = ("needs:user", "user:todo")
# Agents and the user share an account, so only the start of a comment tells them apart: docs/rules.md, "Comments of the user".
AGENT_STARTS = ("<!-- agent", "作業の記録:", "人の作業:")
SEARCH = f"user:@me is:open archived:false label:{','.join(LABELS)}"
FIELDS = """number url repository { nameWithOwner } labels(first: 50) { nodes { name } }
  comments(last: 20) { nodes { url createdAt viewerDidAuthor body } }
  timelineItems(last: 50, itemTypes: [LABELED_EVENT]) { nodes { ... on LabeledEvent { createdAt label { name } } } }"""
QUERY = f"""query($search: String!, $endCursor: String) {{
  search(query: $search, type: ISSUE, first: 50, after: $endCursor) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{ ... on Issue {{ {FIELDS} }} ... on PullRequest {{ {FIELDS} }} }}
  }}
}}"""
INTERVAL = 60
TIMEOUT = 30
# After an hour without an answer, something is wrong that waiting does not repair, such as a login that has ended.
MAX_FAILURES = 60


def fetch() -> list[dict[str, Any]]:
    command = [
        "gh",
        "api",
        "graphql",
        "--paginate",
        "-f",
        f"query={QUERY}",
        "-f",
        f"search={SEARCH}",
        "--jq",
        ".data.search.nodes[]",
    ]
    done = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=TIMEOUT, check=True)
    return [json.loads(line) for line in done.stdout.splitlines() if line]


def waiting_since(item: dict[str, Any]) -> str:
    """The time from which the item has had one of the labels that it has now."""
    now = {label["name"] for label in item["labels"]["nodes"]}.intersection(LABELS)
    latest: dict[str, str] = {}
    for event in item["timelineItems"]["nodes"]:
        name = event["label"]["name"]
        if name in now:
            latest[name] = max(latest.get(name, ""), event["createdAt"])
    return min(latest.values(), default="")


def by_user(comment: dict[str, Any]) -> bool:
    return comment["viewerDidAuthor"] and not comment["body"].lstrip().startswith(AGENT_STARTS)


def collect(items: list[dict[str, Any]], state: dict[str, Any]) -> bool:
    """Add the new comments of the user to `pending`, and say whether there were any."""
    found = False
    for item in items:
        name = f"{item['repository']['nameWithOwner']}#{item['number']}"
        after = max(state["since"], waiting_since(item), state["seen"].get(name, ""))
        new = [comment for comment in item["comments"]["nodes"] if by_user(comment) and comment["createdAt"] > after]
        if new:
            found = True
            state["seen"][name] = new[-1]["createdAt"]
            state["pending"].setdefault(name, new[0]["url"])
    return found


def load(path: Path) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"since": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "seen": {}, "pending": {}}


def save(path: Path, state: dict[str, Any]) -> None:
    new = path.with_suffix(".new")
    new.write_text(json.dumps(state, indent=1), encoding="utf-8")
    new.replace(path)


def show(state: dict[str, Any]) -> None:
    for name, url in state["pending"].items():
        print(name, url)


def watch(path: Path, interval: float) -> int:
    state = load(path)
    save(path, state)
    failures = 0
    while failures < MAX_FAILURES:
        try:
            found = collect(fetch(), state)
            failures = 0
        except (subprocess.SubprocessError, json.JSONDecodeError) as error:
            failures += 1
            # Not the error itself, because it repeats the whole query.
            reason = (getattr(error, "stderr", None) or type(error).__name__).strip()
            print(f"{datetime.now():%H:%M:%S} GitHub did not answer: {reason[:200]}", file=sys.stderr, flush=True)
            found = False
        if found:
            save(path, state)
            show(state)
            return 0
        time.sleep(interval)
    print(f"Stopped after {MAX_FAILURES} failures in a row.", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--pending", action="store_true", help="print what no session has been told about yet")
    parser.add_argument("--delivered", nargs="+", metavar="OWNER/REPO#NUMBER", help="forget these, their sessions know")
    parser.add_argument("--state", type=Path, default=STATE, help="file with what was found before")
    parser.add_argument("--interval", type=float, default=INTERVAL, help="seconds between two searches")
    args = parser.parse_args()
    if not (args.pending or args.delivered):
        return watch(args.state, args.interval)
    state = load(args.state)
    if args.delivered:
        unknown = [name for name in args.delivered if name not in state["pending"]]
        if unknown:
            parser.error(f"not pending: {', '.join(unknown)}")
        for name in args.delivered:
            del state["pending"][name]
        save(args.state, state)
    show(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
