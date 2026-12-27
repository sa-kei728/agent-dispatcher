"""Repeat: look at the Workers, look at GitHub, start what may start."""

import fcntl
import sys
import time
from datetime import UTC, datetime

from agent_dispatcher.config import ConfigError
from agent_dispatcher.github import GitHubError
from agent_dispatcher.store import State
from agent_dispatcher.tasks import branch_name, make_plan
from agent_dispatcher.worker import PROMPT, IsolationError
from agent_dispatcher.workspace import WorkspaceError


def say(text):
    print(f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} {text}", file=sys.stderr, flush=True)


class Lock:
    """Only one Dispatcher at a time works on a repository."""

    def __init__(self, folder):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.file = open(folder / "lock", "w", encoding="utf-8")  # noqa: SIM115  # stays open while the Dispatcher runs

    def take(self):
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.file.close()


class Dispatcher:
    def __init__(self, config, store, github, workspaces, workers):
        self.config, self.store, self.github = config, store, github
        self.workspaces, self.workers = workspaces, workers

    def write_input(self, issue, comments, issues):
        folder = self.workers.input(issue.number)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        texts = {
            "issue.md": f"# {issue.title}\n\n{issue.body}\n",
            "comments.md": "\n\n---\n\n".join(comments.texts) or "なし",
            # Titles of other people are not checked by anybody, so they stay out.
            "issues.md": "\n".join(f"#{i.number} {i.title}" for i in issues if i.author in self.config.approvers) or "なし",
            "prompt.txt": PROMPT.format(number=issue.number, folder=folder, branch=branch_name(issue.number)),
        }
        if comments.others:
            texts["comments.md"] += f"\n\n(許可者ではない人のコメントが{comments.others}件ある。内容は渡していない)"
        for name, text in texts.items():
            (folder / name).write_text(text, encoding="utf-8")

    def start(self, issue, snapshot):
        """Start one task. The state is saved first, so a crash never leads to a second Worker."""
        comments = self.github.comments(issue.number, self.config.approvers)
        run = self.store.start(issue.number, issue.approval.at, datetime.now(UTC))
        try:
            work = self.workspaces.prepare(issue.number, snapshot.default_branch)
            self.write_input(issue, comments, snapshot.issues)
            self.workers.probe(issue.number, work)
            self.workers.launch(run, work)
        except (WorkspaceError, IsolationError, ConfigError, OSError) as error:
            self.store.finish(run, State.FAILED, str(error), datetime.now(UTC), {})
            say(f"#{issue.number} 失敗: {error}")
        else:
            say(f"#{issue.number} 開始: {issue.title}")

    def collect(self):
        """Move the tasks of ended Workers to their next state."""
        for run in self.store.open_runs():
            outcome = self.workers.poll(run)
            if not outcome:
                continue
            state, reason = outcome.state, outcome.reason
            if self.store.fact(f"stop {run.id}"):
                state, reason = State.STOPPED, "停止の操作"
            if outcome.usage:
                self.store.set_fact("usage", self.store.fact("usage", {}) | outcome.usage)
            self.store.finish(run, state, reason, datetime.now(UTC), outcome.result)
            say(f"#{run.issue} {state}{': ' if reason else ''}{reason}")

    def round(self):
        """Do everything once. Without a complete answer from GitHub, nothing new starts."""
        self.collect()
        if self.store.fact("stopping"):
            return
        try:
            snapshot = self.github.snapshot()
            plan = make_plan(snapshot, self.store.records(), self.config, datetime.now(UTC), self.store.start_times(),
                             self.store.fact("usage", {}), self.store.fact("paused", False))  # fmt: skip
            for issue in plan.start:
                self.start(issue, snapshot)
        except GitHubError as error:
            say(f"新しいタスクを始めません: {error}")

    def run(self, once=False):
        """Repeat until somebody asks to stop and no Worker is left."""
        self.store.set_fact("stopping", False)
        while True:
            self.round()
            deadline = time.monotonic() + self.config.limits.check_seconds
            while not once and time.monotonic() < deadline and not self.store.fact("stopping"):
                time.sleep(0.5)
            if once or (self.store.fact("stopping") and not self.store.open_runs()):
                return
            if self.store.fact("stopping"):
                time.sleep(0.5)

    @staticmethod
    def request_stop(store, workers, number=None):
        """Stop the Worker of one task, or of all tasks. Return the numbers."""
        found = [run for run in store.open_runs() if number in (None, run.issue)]
        for run in found:
            store.set_fact(f"stop {run.id}", True)
            workers.stop(run.issue)
        return [run.issue for run in found]
