"""Repeat: look at the Workers, look at GitHub, start what may start."""

import fcntl
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime

from agent_dispatcher import guides
from agent_dispatcher.config import ConfigError
from agent_dispatcher.github import GitHubError
from agent_dispatcher.publish import Publisher, wait
from agent_dispatcher.shared import STOP, Shared, Told
from agent_dispatcher.store import Kind, State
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
LOCK_SECONDS = 1  # how long to wait for commands that only look whether a Dispatcher runs


def say(text):
    print(f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} {text}", file=sys.stderr, flush=True)


class Lock:
    """Only one Dispatcher at a time works on a repository."""

    def __init__(self, folder):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.file = open(folder / "lock", "w", encoding="utf-8")  # stays open while the Dispatcher runs

    def _get(self, kind):
        try:
            fcntl.flock(self.file, kind | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def take(self):
        """Become the Dispatcher. A command that only looks holds the lock for a moment, so one refusal says nothing."""
        deadline = time.monotonic() + LOCK_SECONDS
        while not self._get(fcntl.LOCK_EX):
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
        return True

    def is_free(self):
        """Tell whether no Dispatcher runs. Several commands can look at the same time."""
        return self._get(fcntl.LOCK_SH)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.file.close()


class Dispatcher:
    def __init__(self, config, store, github, workspaces, workers):
        self.config, self.store, self.github = config, store, github
        self.workspaces, self.workers = workspaces, workers
        self.publisher = Publisher(config, store, github, workspaces, workers)
        self.shared, self.problem = Shared(config, store), None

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
            if record.state is State.VERIFYING:
                self.guarded(record, self.publisher.verify, record)
        return self.report(before)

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
        self.collect()
        self.shared.send()  # what an earlier round could not write
        before = self.states()
        try:
            snapshot = self.github.snapshot()
            self.reflect(snapshot)
            for record in self.store.records().values():
                if record.state is State.PUBLISHING:
                    self.guarded(record, self.publisher.publish, record, snapshot)
            if not self.store.fact("stopping"):
                self.start_new(snapshot)
            for record in self.store.records().values():
                if record.notice:
                    self.publisher.notify(record)
        except GitHubError as error:
            say(f"GitHubの確認を途中でやめました。次の確認でやり直します: {error}")
        self.report(before)

    def start_new(self, snapshot):
        known = self.shared.known()
        if known.problem != self.problem:
            self.problem = known.problem
            say(known.problem or "利用枠の共有の記録を、また使えるようになりました")
        plan = make_plan(snapshot, self.store.records(), self.config, datetime.now(UTC), self.store.start_times(),
                         known, self.store.fact("paused", False))  # fmt: skip
        for issue, kind, text in plan.blocked:
            self.store.refuse(issue.number, issue.title, issue.approval.at, kind, text)
        for issue in plan.start:
            self.start(issue, snapshot)

    def at_work(self):
        return any(
            record.state in (State.RUNNING, State.VERIFYING) and record.active
            for record in self.store.records().values()
        )

    def run(self, once=False):
        """Repeat until somebody asks to stop and no Worker is left."""
        self.store.set_fact("stopping", False)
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
