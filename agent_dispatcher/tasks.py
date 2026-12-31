"""Decide which tasks start next, and why the others do not. No input or output, so the same facts give the same answer."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from agent_dispatcher.config import Config, Limits
from agent_dispatcher.shared import FIVE_HOURS, WEEK, Known
from agent_dispatcher.store import NEW_APPROVAL_RESTARTS, Kind, Record, State

HIGH, LOW = "priority:high", "priority:low"
PRIORITIES = (HIGH, None, LOW)
READY = "agent:ready"
CHAT = "agent:chat"  # an agent in a chat session works on the issue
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
    pulls: frozenset[int] = frozenset()  # the numbers of the open pull requests


@dataclass(frozen=True)
class Comments:
    texts: tuple[str, ...]  # from approvers
    others: int  # how many came from other people


@dataclass(frozen=True)
class Plan:
    start: tuple[Issue, ...]
    waiting: tuple[Issue, ...]  # could start, but there is no place now
    refused: tuple[tuple[Issue, str], ...]
    blocked: tuple[tuple[Issue, Kind, str], ...]  # refused, and only the developer can change that. Not recorded yet.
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
    rest = re.sub(
        r"^\s*(([-*+]|\d+\.)(\s+|$))?(\[[ xX]?\])?|_No response_|^\s*#+.*", "", "\n".join(found), flags=re.MULTILINE
    )
    return bool(rest.strip())


def held_by_record(issue: Issue, record: Record, now: datetime) -> str | None:
    """Return the state of a task that ran before, unless it goes on now."""
    if record.wake_at and record.state is not State.PUBLISHING:
        return (
            f"{record.state}: {record.reason}。{record.wake_at.astimezone():%m-%d %H:%M}から続ける"
            if record.wake_at > now
            else None
        )
    if record.state in NEW_APPROVAL_RESTARTS and issue.approval.at > record.approved_at:
        return None
    return f"{record.state}: {record.reason or record.kind.label}" if record.kind else str(record.state)


def not_yet(issue: Issue, record: Record | None, config: Config, now: datetime) -> str | None:
    """Return why an approved issue has to wait, whatever its text says. Nothing is recorded, so it starts when the reason is gone."""
    if not issue.approval or issue.approval.by not in config.approvers:
        return f"許可者ではない人が{READY}を付けた"
    if issue.changed_at and issue.changed_at >= issue.approval.at:
        return f"許可の後に題名か本文が変わった。確かめてから{READY}を付け直す"
    if record and (held := held_by_record(issue, record, now)):
        return held
    if CHAT in issue.labels:
        return f"チャットのエージェントが作業中({CHAT}が付いている)。外れると始める"
    open_dependencies = [item.name for item in issue.dependencies if not item.completed]
    if open_dependencies:
        return f"依存待ち: {'、'.join(open_dependencies)}"
    return None


@dataclass(frozen=True)
class Room:
    """The memory that all Dispatchers of this PC share, in GiB. With a problem nobody knows how much is in use."""

    limit: int
    used: int | None
    first: str | None = None  # the target repository whose Dispatcher waits for memory and comes before this one
    problem: str | None = None

    def refuses(self, gb: int) -> str | None:
        """Return why a task that needs gb has to wait. A task above the limit runs when it is the only one."""
        if self.used is None:
            return self.problem
        if self.used and self.used + gb > self.limit:
            return f"全体のメモリの上限({self.limit} GB、今の合計{self.used} GB)"
        if self.first:
            return f"全体のメモリの空きを、{self.first}が先に待っている"
        return None

    def places(self, gb: int) -> int:
        """Return how many tasks that need gb each may start."""
        if self.used is None or self.refuses(gb):
            return 0
        return max(1, (self.limit - self.used) // gb)


def refusal(issue, record, snapshot, config, now):
    """Return why an approved issue does not start: a text, or a kind and a text when the developer must act. Or None."""
    if reason := not_yet(issue, record, config, now):
        return reason
    wanted = config.acceptance_headings
    names = [wanted[issue.type]] if issue.type in wanted else list(wanted.values())
    if not any(has_content(issue.body, name) for name in names):
        return Kind.CRITERIA, f"受け入れ条件がない。見出し「{'」か「'.join(names)}」に書く"
    if not record and branch_name(issue.number) in snapshot.branches:
        return Kind.FOREIGN, f"記録がないのに、{branch_name(issue.number)}のブランチかPRがある"
    return None


def held_by_claude(known: Known, now: datetime, limits: Limits) -> str | None:
    """Return why the limits or the login of Claude let no task start."""
    if known.problem:
        return "共有の記録を使えない"
    hold = known.hold
    if hold and (hold["until"] is None or now.timestamp() < hold["until"]):
        until = (
            f"{datetime.fromtimestamp(hold['until']).astimezone():%m-%d %H:%M}まで"
            if hold["until"]
            else "`resume`するまで"
        )
        return f"{hold['reason']}({until})"
    for name, limit in ((FIVE_HOURS, limits.stop_at_5h_percent), (WEEK, limits.stop_at_week_percent)):
        used = known.usage.get(name)
        if used and used["percent"] >= limit and now.timestamp() < used["resets_at"]:
            return f"Claudeの{name}を{used['percent']:.0f}%使った(上限{limit}%)"
    return None


def places(
    records: dict[int, Record],
    start_times: Iterable[datetime],
    known: Known,
    paused: bool,
    now: datetime,
    limits: Limits,
    room: Room | None = None,
) -> tuple[int, str]:
    """Return how many tasks may start now, and why not more. Without room, the memory of the PC does not count."""
    if paused:
        return 0, "一時停止中"
    if why := held_by_claude(known, now, limits):
        return 0, why
    counts = [
        (
            limits.starts_per_day - sum(now - at < DAY for at in start_times),
            f"24時間の起動回数の上限({limits.starts_per_day})",
        ),
        (
            limits.waiting_for_review - sum(record.state is State.REVIEW for record in records.values()),
            f"レビュー待ちの上限({limits.waiting_for_review})",
        ),
        (
            limits.workers - sum(record.active for record in records.values()),
            f"同時に動くWorkerの上限({limits.workers})",
        ),
    ]
    if room:
        full = f"全体のメモリの上限({room.limit} GB、今の合計{room.used} GB)"
        counts.append((room.places(limits.memory_gb), room.refuses(limits.memory_gb) or full))
    return min(counts, key=lambda count: count[0])  # the first one of equal counts


def make_plan(snapshot, records, config, now, start_times=(), known=Known(), paused=False, room=None):
    approved = sorted((issue for issue in snapshot.issues if READY in issue.labels), key=lambda issue: issue.rank)
    answers = [(issue, refusal(issue, records.get(issue.number), snapshot, config, now)) for issue in approved]
    ready = [issue for issue, answer in answers if answer is None]
    count, why = places(records, start_times, known, paused, now, config.limits, room)
    count = max(count, 0)
    blocked = [(issue, *answer) for issue, answer in answers if isinstance(answer, tuple)]
    texts = {issue.number: f"{kind.state}: {text}" for issue, kind, text in blocked}
    return Plan(
        start=tuple(ready[:count]),
        waiting=tuple(ready[count:]),
        refused=tuple((issue, texts.get(issue.number, answer)) for issue, answer in answers if answer),
        blocked=tuple(blocked),
        hold=why if len(ready) > count or paused or known.hold or known.problem else None,
    )
