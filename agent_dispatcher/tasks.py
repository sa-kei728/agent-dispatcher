"""Decide which tasks start next, and why the others do not. No input or output, so the same facts give the same answer."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from agent_dispatcher.store import AT_WORK, NEW_APPROVAL_RESTARTS, State

PRIORITIES = ("priority:high", None, "priority:low")
READY = "agent:ready"
DAY = timedelta(hours=24)


@dataclass(frozen=True)
class Approval:
    by: str | None
    at: datetime


@dataclass(frozen=True)
class Dependency:
    name: str
    completed: bool


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str
    type: str | None
    labels: frozenset[str]
    approval: Approval | None  # the last time somebody added the label
    changed_at: datetime | None  # the last change of the title or the body
    dependencies: tuple[Dependency, ...]
    author: str | None

    @property
    def rank(self):
        """Sort key. The highest priority label counts."""
        place = min((i for i, name in enumerate(PRIORITIES) if name in self.labels), default=PRIORITIES.index(None))
        return place, self.number


@dataclass(frozen=True)
class Snapshot:
    default_branch: str
    issues: tuple[Issue, ...]
    branches: frozenset[str]  # agent branches, and branches of open pull requests


@dataclass(frozen=True)
class Comments:
    texts: tuple[str, ...]  # from approvers
    others: int  # how many came from other people


@dataclass(frozen=True)
class Plan:
    start: tuple[Issue, ...]
    waiting: tuple[Issue, ...]  # could start, but there is no place now
    refused: tuple[tuple[Issue, str], ...]
    hold: str | None  # why there is no place


def branch_name(number):
    return f"agent/issue-{number}"


def has_content(body, heading):
    """Tell whether a Markdown heading exists and has something below it."""
    level, found, fence = 0, [], False
    for line in re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL).splitlines():
        fence ^= line.lstrip().startswith("```")
        match = None if fence else re.match(r"(#+)\s+(.*?)\s*#*\s*$", line)
        if match and level and len(match[1]) <= level:
            level = 0
        elif level:
            found.append(line)
        if match and match[2] == heading:
            level = len(match[1])
    rest = re.sub(r"^\s*(([-*+]|\d+\.)(\s+|$))?(\[[ xX]?\])?|_No response_|^\s*#+.*", "", "\n".join(found), flags=re.MULTILINE)
    return bool(rest.strip())


def refusal(issue, record, snapshot, config):
    """Return why an approved issue does not start, or None."""
    if not issue.approval or issue.approval.by not in config.approvers:
        return f"許可者ではない人が{READY}を付けた"
    if issue.changed_at and issue.changed_at >= issue.approval.at:
        return f"許可の後に題名か本文が変わった。確かめてから{READY}を付け直す"
    if record and not (record.state in NEW_APPROVAL_RESTARTS and issue.approval.at > record.approved_at):
        return f"{record.state}: {record.reason}" if record.reason else str(record.state)
    open_dependencies = [item.name for item in issue.dependencies if not item.completed]
    if open_dependencies:
        return f"依存待ち: {'、'.join(open_dependencies)}"
    wanted = config.acceptance_headings
    names = [wanted[issue.type]] if issue.type in wanted else list(wanted.values())
    if not any(has_content(issue.body, name) for name in names):
        return f"{State.DECISION}: 受け入れ条件がない。見出し「{'」か「'.join(names)}」に書く"
    if not record and branch_name(issue.number) in snapshot.branches:
        return f"{State.UNKNOWN}: 記録がないのに、{branch_name(issue.number)}のブランチかPRがある"
    return None


def places(records, start_times, usage, paused, now, limits):
    """Return how many tasks may start now, and why not more."""
    states = [record.state for record in records.values()]
    if paused:
        return 0, "一時停止中"
    for name, limit in (("5時間枠", limits.stop_at_5h_percent), ("週の枠", limits.stop_at_week_percent)):
        used = usage.get(name)
        if used and used["percent"] >= limit and now.timestamp() < used["resets_at"]:
            return 0, f"Claudeの{name}を{used['percent']:.0f}%使った(上限{limit}%)"
    return min(
        (limits.workers - sum(state in AT_WORK for state in states), f"同時に動くWorkerの上限({limits.workers})"),
        (limits.starts_per_day - sum(now - at < DAY for at in start_times), f"24時間の起動回数の上限({limits.starts_per_day})"),
        (limits.waiting_for_review - states.count(State.REVIEW), f"レビュー待ちの上限({limits.waiting_for_review})"),
    )


def make_plan(snapshot, records, config, now, start_times=(), usage=None, paused=False):
    approved = sorted((issue for issue in snapshot.issues if READY in issue.labels), key=lambda issue: issue.rank)
    answers = [(issue, refusal(issue, records.get(issue.number), snapshot, config)) for issue in approved]
    ready = [issue for issue, reason in answers if reason is None]
    count, hold = places(records, start_times, usage or {}, paused, now, config.limits)
    count = max(count, 0)
    return Plan(
        start=tuple(ready[:count]),
        waiting=tuple(ready[count:]),
        refused=tuple((issue, reason) for issue, reason in answers if reason),
        hold=hold if len(ready) > count or paused else None,
    )
