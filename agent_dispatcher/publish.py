"""Verify what a Worker did, and turn it into a pull request, comments, and issues."""

import re
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_dispatcher.github import MARK, GitHubError
from agent_dispatcher.redact import Rules
from agent_dispatcher.store import Kind, State
from agent_dispatcher.tasks import branch_name
from agent_dispatcher.worker import NEWS, Check
from agent_dispatcher.workspace import ChangesError, WorkspaceError, restore

WAITS = (timedelta(minutes=1), timedelta(minutes=5))  # before a transient failure is tried again. The last one repeats.
BEGIN, END = f"{MARK}:begin -->", f"{MARK}:end -->"
BODY = 50_000  # characters of a text from a Worker. GitHub takes 65536 for the whole body.
FOLLOW_UPS = 5


def wait(attempts):
    return datetime.now(UTC) + WAITS[min(attempts, len(WAITS) - 1)]


def public(text, work):
    """Take the folders of this computer out of a text."""
    return text.replace(f"{work}/repo/", "").replace(str(work), "(作業領域)").replace(str(Path.home()), "~")


def cut(text, size):
    return text if len(text) <= size else text[:size] + "\n\n(長いので、ここで切りました。続きは開発PCのログにあります)"


def quoted(text):
    return "\n".join(f"> {line}" for line in text.splitlines())


def pull_section(report, checks, requirements):
    """Return the part of a pull request that the Dispatcher writes. What the developer must know comes first."""
    unsure = [f"検証「{check['name']}」: {check['detail']}" for check in checks if check["result"] != Check.PASSED]
    if not checks:
        unsure.append("検証コマンドが1つも設定されていない")
    unsure += [f"Workerの報告: {text}" for text in report["unverified"]]
    unstable = [f"{check['name']}: 1回目は{check['first']}" for check in checks if check.get("first")]
    parts = []
    if requirements:
        parts.append(
            "> [!IMPORTANT]\n> **要求を定めたファイルを変えています**\n"
            + quoted("\n".join(f"- `{name}`" for name in requirements))
        )
    if unsure:
        parts.append(
            "> [!WARNING]\n> **未確認**\n" + quoted("\n".join(f"- {' '.join(text.split())}" for text in unsure))
        )
    if unstable:
        parts.append("> [!WARNING]\n> **1回目に失敗し、やり直しで通った検証**\n" + quoted("\n".join(f"- {text}" for text in unstable))
                     + "\n>\n> 変更が原因で不安定になったのかを、確かめてください。")  # fmt: skip
    if checks:
        rows = [f"| {check['name']} | {check['result']} | {check['detail']} |" for check in checks]
        parts.append(
            "Dispatcherが、隔離の中で実行した結果です。\n\n| 検証 | 結果 | 補足 |\n|---|---|---|\n" + "\n".join(rows)
        )
    rest = report["follow_ups"][FOLLOW_UPS:]
    if rest:
        parts.append("登録していない課題:\n\n" + "\n".join(f"- {item['type']}: {item['title']}" for item in rest))
    return f"{BEGIN}\n" + "\n\n".join(parts) + f"\n{END}"


def pull_body(number, report, section, old=None):
    """Return the text of a pull request. In an old text, only the part of the Dispatcher changes."""
    if old is not None and BEGIN in old and END in old:
        return old[: old.index(BEGIN)] + section + old[old.index(END) + len(END) :]
    text = cut((report["pull_request"] or {}).get("body") or report["summary"], BODY)
    if not re.search(rf"\b(close[sd]?|fix(es|ed)?|resolve[sd]?):?\s+#{number}\b", text, re.IGNORECASE):
        text += f"\n\nCloses #{number}"
    return f"{section}\n\n{text}" if old is None else f"{section}\n\n{old}"


def follow_up_body(number, body):
    return f"{body}\n\n---\n\n#{number}の作業中に、AIが見つけた課題です。確かめて、進めるときに`agent:ready`を付けてください。"


def comment_body(record, work):
    """Return the comment that says why a task stopped. It has no logs and no folders of this computer."""
    text = f"**{record.state}**: {record.kind.label}\n"
    if record.reason:
        text += f"\n{quoted(cut(public(record.reason, work), 3000))}\n"
    return f"{text}\n次にできること: {record.kind.next_step}"


class Publisher:
    def __init__(self, config, store, github, workspaces, workers):
        self.config, self.store, self.github = config, store, github
        self.workspaces, self.workers = workspaces, workers

    # verify

    def verify(self, record):
        """Go one step further with the changes of a task. Each step can be repeated after a crash."""
        run, number = self.store.last_run(record.issue), record.issue
        if self.workers.running(number):
            return
        stopped = self.store.fact(f"stop {run.id}")
        if stopped:
            self.store.end(number, Kind[stopped])
            return
        work = self.workspaces.folder(number)
        if not run.result.get("commit"):
            try:
                commit = self.workspaces.take(
                    number, lambda text: self.workers.inside(number, work, text), bool(record.pull)
                )
                self.workspaces.refuse_workflows(number)
            except ChangesError as error:
                self.store.end(number, Kind.CHANGES, str(error))
                return
            run = self.store.note(run, commit=commit)
        checks = []
        for place, command in enumerate(self.config.verify, 1):
            check = self.check(run, work, place, command)
            if not check:
                return
            checks.append(check)
        run = self.store.note(run, checks=[asdict(check) for check in checks])
        failed = [f"{check.name}({f'1回目: {check.first}、2回目: ' if check.first else ''}{check.detail})"
                  for check in checks if check.result == Check.FAILED]  # fmt: skip
        if failed:
            self.store.end(number, Kind.VERIFY, "、".join(failed))
            return
        secrets = self.secrets(number, run.result)
        if secrets:
            self.store.end(number, Kind.SECRET, "\n".join(secrets))
            return
        changed = set(self.workspaces.changed_files(number, run.result["commit"]))
        requirements = [name for name in self.config.requirement_files if name in changed]
        self.store.note(run, requirements=requirements)
        self.store.move(number, State.PUBLISHING)

    def check(self, run, work, place, command):
        """Return the last result of a verification command, or None after starting a run of it. Only a failure gets a second run."""
        first = self.workers.check(run, place, command)
        if not first:
            self.workers.launch_check(run, work, place, command)
            return None
        if not first.may_run_again:
            return first
        second = self.workers.check(run, place, command, again=True)
        if second:
            return replace(second, first=first.detail)
        # The first run may have changed files, and then the second one would not check the commit.
        if self.workers.inside(run.issue, work, restore(run.result["commit"])) is None:
            return replace(first, detail=f"{first.detail}。作業領域をコミットの内容に戻せず、やり直していない")
        self.workers.launch_check(run, work, place, command, again=True)
        return None

    def secrets(self, number, result):
        """Return the kind and the place of each secret that would go to GitHub, but never the secret itself."""
        rules = Rules(**self.config.secret_rules)
        report = result["report"]
        found = [
            (kind, place)
            for place, text in self.workspaces.added_lines(number, result["commit"])
            for kind in rules.find(text)
        ]
        texts = {"PRの本文": report["pull_request"], "報告": [report["summary"], report["unverified"]]}
        texts |= {f"見つけた課題{place}": item for place, item in enumerate(report["follow_ups"], 1)}
        # The report comes from the log, so its secrets are already taken out.
        found += [(kind, place) for place, value in texts.items() for kind in rules.hidden(str(value))]
        return list(dict.fromkeys(f"{kind}: {rules.hide(place)}" for kind, place in found))

    # publish

    def publish(self, record, snapshot):
        """Push, open the pull request, and register the issues that the Worker found. Safe to repeat from any point."""
        if record.wake_at and record.wake_at > datetime.now(UTC):
            return
        number, run = record.issue, self.store.last_run(record.issue)
        report, work = run.result["report"], self.workspaces.folder(record.issue)
        try:
            behind = self.workspaces.behind(number, run.result["commit"], snapshot.default_branch, snapshot.branches)
            if behind:
                news = self.workers.input(number) / NEWS
                self.workspaces.take_in(
                    number, snapshot.default_branch, behind, news, lambda text: self.workers.inside(number, work, text)
                )
                # What is pushed must be what was verified. After a crash between the two, the old commit comes back here.
                self.store.move(number, State.VERIFYING, reason=f"GitHubで{behind}が進んだので、取り込んで検証し直す")
                self.store.note(run, commit=None)
                return
            self.workspaces.push(number, run.result["commit"], snapshot.default_branch)
            section = public(pull_section(report, run.result["checks"], run.result["requirements"]), work)
            title = " ".join(((report["pull_request"] or {}).get("title") or record.title).split())
            pull = self.github.save_pull(
                branch_name(number), snapshot.default_branch, public(title, work)[:250],
                lambda old: public(pull_body(number, report, section, old), work),
            )  # fmt: skip
            self.store.set_pull(number, pull)
            found = [
                (item["type"], " ".join(public(item["title"], work).split())[:250],
                 follow_up_body(number, cut(public(item["body"], work), BODY)))
                for item in report["follow_ups"][:FOLLOW_UPS]
            ]  # fmt: skip
            if found:
                self.github.create_issues(found)
        except ChangesError as error:
            self.store.end(number, Kind.CHANGES, str(error))
        except (GitHubError, WorkspaceError) as error:
            if not error.transient:
                self.store.end(number, Kind.OTHER, f"PRを作れない: {error}")
            elif record.attempts >= self.config.limits.retries:
                self.store.end(number, Kind.TRANSIENT, f"PRを作れない: {error}")
            else:
                self.store.move(
                    number, State.PUBLISHING, Kind.TRANSIENT, str(error), wait(record.attempts), record.attempts + 1
                )
        else:
            self.store.move(number, State.REVIEW)

    def notify(self, record):
        """Write the comment that a task is waiting for the developer. Exactly one for each time."""
        rules = Rules(**self.config.secret_rules)
        body = rules.hide(comment_body(record, self.workspaces.folder(record.issue)))
        self.github.comment_once(record.issue, f"{MARK} {record.notice} -->", body)
        self.store.noticed(record)
