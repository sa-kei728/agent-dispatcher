"""Repeat: look at the Workers, look at GitHub, start what may start."""

import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime

from agent_dispatcher import guides
from agent_dispatcher.config import ConfigError
from agent_dispatcher.github import GitHubError
from agent_dispatcher.memory import Memory
from agent_dispatcher.publish import Publisher, wait
from agent_dispatcher.shared import STOP, Shared, Told
from agent_dispatcher.store import Kind, Record, State
from agent_dispatcher.tasks import CHAT, READY, branch_name, make_plan
from agent_dispatcher.worker import (
    AGAIN,
    GO_ON,
    MOVED,
    NEWS,
    PROMPT,
    REMOVE,
    REVIEW,
    TIME,
    IsolationError,
    Outcome,
    times,
)
from agent_dispatcher.workspace import ChangesError, WorkspaceError


LOOK_SECONDS = 1  # how often to look at the Workers between two rounds


def say(text):
    print(f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} {text}", file=sys.stderr, flush=True)


class Dispatcher:
    def __init__(self, config, store, github, workspaces, workers, memory_gb: int):
        self.config, self.store, self.github = config, store, github
        self.workspaces, self.workers = workspaces, workers
        self.publisher = Publisher(config, store, github, workspaces, workers)
        self.shared = Shared(config, store)
        self.problem: str | None = None
        self.memory = Memory(config, memory_gb, self.shared)
        self.lacking: str | None = None  # why a task had to wait for memory in this round

    def write_input(self, issue, record, comments, snapshot, session, moved):
        """Write the files for a Worker, and return nothing. The Worker can only read them."""
        folder = self.workers.input(issue.number)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        names = {
            "number": issue.number,
            "folder": folder,
            "branch": branch_name(issue.number),
            "default": snapshot.default_branch,
        }
        review = self.github.pull(record.pull, self.config.approvers)[1] if record and record.pull else None
        parts = (
            [GO_ON] if session else [PROMPT, AGAIN if record else "", MOVED if moved else "", REVIEW if review else ""]
        )
        workflows = self.workspaces.own_workflows(issue.number)
        if workflows:  # also for a session that goes on, until the Dispatcher saw that they are gone
            parts.append(REMOVE)
            names["workflows"] = "、".join(workflows)
        names |= times(
            datetime.now().astimezone(), self.config.limits.task_minutes
        )  # the Worker starts right after this
        texts = {
            "issue.md": f"# {issue.title}\n\n{issue.body}\n",
            "comments.md": show_comments(comments),
            "review.md": show_comments(review) if review else "なし",
            # Titles of other people are not checked by anybody, so they stay out.
            "issues.md": "\n".join(
                f"#{i.number} {i.title}" for i in snapshot.issues if i.author in self.config.approvers
            )
            or "なし",
            "prompt.txt": "".join([*parts, TIME]).format(**names),
        }
        if not session:  # a session that goes on keeps what it got
            texts["prompt.txt"] += guides.put(folder, guides.chosen(self.config.skills, issue.number))
        for name, text in texts.items():
            (folder / name).write_text(text, encoding="utf-8")

    def start(self, issue, snapshot):
        """Start one task. The state is saved first, so a crash never leads to a second Worker."""
        number = issue.number
        record, before = self.store.records().get(number), self.store.last_run(number)
        comments = self.github.comments(number, self.config.approvers)
        # A task that was interrupted goes on in the same session. Others start with what the developer wrote since then.
        interrupted = record and record.state in (State.RUNNING, State.LIMITED)
        session = before.result.get("session") if interrupted and before else None
        run = self.store.start(number, issue.title, issue.approval.at, datetime.now(UTC))
        try:
            news = self.workers.input(number) / NEWS
            news.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            work = self.workspaces.prepare(number, snapshot.default_branch, snapshot.branches, news)
            self.workers.probe(number, work)
            # A session that goes on does not expect other files. Its changes are merged before the push.
            moved = not session and not self.workspaces.catch_up(
                number, news, lambda text: self.workers.inside(number, work, text)
            )
            self.write_input(issue, record, comments, snapshot, session, moved)
            self.workers.launch(run, work, session)
        except (WorkspaceError, GitHubError) as error:
            self.finish(
                run, Outcome(Kind.TRANSIENT if error.transient else Kind.OTHER, str(error), {"session": session})
            )
        except ChangesError as error:
            self.finish(run, Outcome(Kind.CHANGES, str(error)))
        except (IsolationError, ConfigError, OSError) as error:
            self.finish(run, Outcome(Kind.OTHER, str(error)))
        else:
            say(f"#{number} 開始: {issue.title}")

    def finish(self, run, outcome):
        """Move a task to where the end of its Worker leads."""
        now, record = datetime.now(UTC), self.store.records()[run.issue]
        kind, reason, state, wake_at, attempts = outcome.kind, outcome.reason, None, None, 0
        stopped = self.store.fact(f"stop {run.id}")
        if stopped:
            kind, reason = Kind[stopped], ""
        if kind is None:
            state = State.VERIFYING
        elif kind is Kind.TRANSIENT and record.attempts < self.config.limits.retries:
            state, wake_at, attempts = State.RUNNING, wait(record.attempts), record.attempts + 1
        elif kind is Kind.LIMIT:
            wake_at = datetime.fromtimestamp(outcome.until, UTC) if outcome.until else now
        told = [*outcome.usage]
        if kind in (Kind.LIMIT, Kind.AUTH):
            told.append(Told(STOP, {"reason": kind.label, "until": outcome.until}, outcome.at or now.isoformat()))
        self.shared.keep(told)
        self.store.finish(run, now, outcome.result, state or kind.state, kind, reason, wake_at, attempts)

    def collect(self):
        """Go on with everything that does not need GitHub. Return whether a task changed its state."""
        before = self.states()
        ended = [(run, outcome) for run in self.store.open_runs() if (outcome := self.workers.poll(run))]
        for run, outcome in ended:
            self.finish(run, outcome)
        if ended:
            self.shared.send()  # now, because the next steps can take long
        for record in self.store.records().values():
            if record.state is State.VERIFYING and self.has_memory(record):
                self.guarded(record, self.publisher.verify, record)
        self.give_back()
        return self.report(before)

    def has_memory(self, record: Record) -> bool:
        """Tell whether a task may go on. One that only waits to try again does not count, as with the limit of Workers."""
        return self.memory.holds(record.issue) or not record.active

    def give_back(self) -> None:
        self.memory.sync({number for number, record in self.store.records().items() if record.active})

    def regain(self) -> None:
        """Ask again for the memory of the tasks at work that an earlier Dispatcher left without a Worker."""
        for number, record in self.store.records().items():
            if record.active and not self.lacking:
                self.lacking = self.memory.ask(number, at_work=True)

    def guarded(self, record, action, *args):
        """One broken task must not stop the others."""
        try:
            action(*args)
        except (WorkspaceError, ConfigError, OSError, subprocess.SubprocessError) as error:
            self.store.end(record.issue, Kind.OTHER, str(error))

    def states(self):
        return {number: (record.state, record.reason) for number, record in self.store.records().items()}

    def report(self, before):
        """Print the tasks that changed."""
        changed = [(number, *now) for number, now in self.states().items() if before.get(number) != now]
        for number, state, reason in changed:
            say(f"#{number} {state}{': ' if reason else ''}{reason}")
        return bool(changed)

    def reflect(self, snapshot):
        """Take over what the developer did on GitHub: merged, closed, or took the approval back."""
        approved = {issue.number for issue in snapshot.issues if READY in issue.labels}
        self.store.set_fact("chat", sorted(issue.number for issue in snapshot.issues if {READY, CHAT} <= issue.labels))
        for record in self.store.records().values():
            number = record.issue
            if record.state in (State.RUNNING, State.VERIFYING, State.LIMITED):
                if number not in approved:
                    self.request_stop(self.store, self.workers, number, Kind.REVOKED)
            elif record.state in (State.PUBLISHING, State.DONE) or not record.pull or record.pull in snapshot.pulls:
                continue
            else:
                state, _ = self.github.pull(record.pull, ())
                if state == "OPEN":
                    continue
                self.workspaces.remove(number)
                shutil.rmtree(self.workers.input(number), ignore_errors=True)
                if state == "MERGED":
                    self.store.move(number, State.DONE)
                elif record.state is not State.STOPPED:
                    self.store.end(number, Kind.CLOSED)
                self.store.set_pull(number, record.pull if state == "MERGED" else None)

    def round(self):
        """Do everything once. Without a complete answer from GitHub, nothing new starts."""
        lacked, self.lacking = self.lacking, None
        self.regain()
        self.collect()
        self.shared.send()  # what an earlier round could not write
        before = self.states()
        try:
            snapshot = self.github.snapshot()
            self.reflect(snapshot)
            for record in self.store.records().values():
                if record.state is State.PUBLISHING and self.has_memory(record):
                    self.guarded(record, self.publisher.publish, record, snapshot)
            if not self.store.fact("stopping"):
                self.start_new(snapshot)
            for record in self.store.records().values():
                if record.notice:
                    self.publisher.notify(record)
            if not self.lacking:
                self.memory.leave()
        except GitHubError as error:
            say(f"GitHubの確認を途中でやめました。次の確認でやり直します: {error}")
        self.give_back()
        if self.lacking and self.lacking != lacked:
            say(f"メモリの空きを待ちます: {self.lacking}")
        self.report(before)

    def start_new(self, snapshot):
        known = self.shared.known()
        if known.problem != self.problem:
            self.problem = known.problem
            say(known.problem or "共有の記録を、また使えるようになりました")
        plan = make_plan(snapshot, self.store.records(), self.config, datetime.now(UTC), self.store.start_times(),
                         known, self.store.fact("paused", False))  # fmt: skip
        for issue, kind, text in plan.blocked:
            self.store.refuse(issue.number, issue.title, issue.approval.at, kind, text)
        for issue in plan.start:
            self.lacking = self.lacking or self.memory.ask(issue.number)
            if self.lacking:
                break
            self.start(issue, snapshot)

    def at_work(self):
        return any(
            record.state in (State.RUNNING, State.VERIFYING) and record.active
            for record in self.store.records().values()
        )

    def run(self, once=False):
        """Repeat until somebody asks to stop and no Worker is left."""
        self.store.set_fact("stopping", False)
        self.memory.begin()
        while True:
            self.round()
            if once or (self.store.fact("stopping") and not self.at_work()):
                return
            deadline = time.monotonic() + self.config.limits.check_seconds
            while time.monotonic() < deadline:
                time.sleep(LOOK_SECONDS)
                # A place became free, or something can be published. No need to wait for the next round.
                if self.collect() or (self.store.fact("stopping") and not self.at_work()):
                    break

    @staticmethod
    def request_stop(store, workers, number=None, kind=Kind.CANCELLED):
        """Stop one task, or all tasks. Return the numbers."""
        found = [
            record for record in store.records().values()
            if (record.active if number is None else record.issue == number)
            and record.state in (State.RUNNING, State.VERIFYING, State.LIMITED)
        ]  # fmt: skip
        for record in found:
            if record.wake_at:  # nothing runs, it only waits
                store.end(record.issue, kind)
            else:
                store.set_fact(f"stop {store.last_run(record.issue).id}", kind.name)
                workers.stop(record.issue)
        return [record.issue for record in found]


def show_comments(comments):
    text = "\n\n---\n\n".join(comments.texts) or "なし"
    if comments.others:
        text += f"\n\n(許可者ではない人のコメントが{comments.others}件ある。内容は渡していない)"
    return text
