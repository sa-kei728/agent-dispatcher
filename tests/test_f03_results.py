"""F03, F02-12, F04-11, F04-13, F06-3 and F06-5: from the end of a Worker to a pull request, and what never reaches GitHub."""

import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from helpers import SandboxTest

from agent_dispatcher import github, publish, worker, workspace
from agent_dispatcher.publish import pull_body, pull_section
from agent_dispatcher.store import State, Store

WORKFLOW = ".github/workflows/ci.yml"
COMMIT = "echo {0} >> {1} && git add {1} && git commit --quiet --message='{0}'"
REPORT = {
    "outcome": "done",
    "summary": "テストは通った",
    "pull_request": {"title": "題名", "body": "本文\n\nCloses #1"},
}


def verify(name, command, extra=""):
    return f"[[verify]]\nname = '{name}'\ncommand = '''{command}'''\n{extra}\n"


class Base(SandboxTest):
    def writes(self):
        return [request["query"].split("{")[1].split("(")[0].strip() for request in self.github.requests
                if request["query"].startswith("mutation")]  # fmt: skip

    def comments(self, number):
        return [comment["body"] for comment in self.github.issues[number]["comments"]]

    def refs(self):
        return set(self.git("for-each-ref", "--format=%(refname:short)", "refs/heads").split())

    def crash_after(self, target, name, when=lambda *args, **kwargs: True):
        """Let the Dispatcher die right after a step. Then a new one goes on."""
        original = getattr(target, name)

        def crashing(*args, **kwargs):
            result = original(*args, **kwargs)
            if when(*args, **kwargs):
                raise KeyboardInterrupt
            return result

        with mock.patch.object(target, name, crashing), self.assertRaises(KeyboardInterrupt):
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                self.once()

    def new_main(self, **files):
        for name, text in files.items():
            path = self.origin / {"workflow": WORKFLOW, "a": "a.txt", "work": "work.txt"}[name]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "--quiet", "--message=newer main")

    def refuse_other_workflows(self):
        """Do what GitHub does with a token that has no permission for workflows."""
        self.new_main(workflow="old\n")
        hook = self.origin / ".git/hooks/update"
        hook.write_text(
            '#!/bin/sh\ngit diff --quiet main "$3" -- .github/workflows || { echo "without workflow scope"; exit 1; }\n'
        )
        hook.chmod(0o755)
        self.write_config(
            'requirement_files = ["a.txt"]\n' + self.config + verify("tests", "git rev-parse HEAD >> ../tmp/seen")
        )

    def verified(self):
        return (self.state / "work/1/tmp/seen").read_text(encoding="utf-8").split()


class ResultsTest(Base):
    def test_f03_1_no_worker_without_acceptance_criteria(self):
        self.github.add(1, body="何か作る")
        self.github.add(2, body="### Acceptance Criteria\n\n- [ ] \n\n### 次")
        for _ in range(3):
            self.once()
        self.assertEqual([self.tasks()[n]["state"] for n in (1, 2)], ["判断待ち"] * 2)
        self.assertFalse((self.state / "logs").exists())
        self.assertEqual([len(self.comments(n)) for n in (1, 2)], [1, 1])  # F04-11
        self.github.edit(1, "### Acceptance Criteria\n\n- 動く")
        self.once()
        self.assertEqual(self.tasks()[1]["state"], "判断待ち")
        self.github.unlabel(1)
        self.github.label(1)
        self.until(1, "レビュー待ち")

    def test_f03_2_the_report_does_not_replace_the_verification(self):
        self.write_config(
            self.config + verify("documents", "true") + verify("tests", "echo output-of-the-test; exit 3")
        )
        self.github.add(1)
        self.behaviour({1: {"report": REPORT}})
        task = self.until(1, "失敗")
        self.assertEqual(
            (task["kind"], task["reason"]), ("検証の失敗", "tests(1回目: 終了コード3、2回目: 終了コード3)")
        )
        self.assertEqual((self.github.pulls, self.refs()), ([], {"main"}))
        self.assertIn("output-of-the-test", self.command("logs", "1")[1])
        for _ in range(2):
            self.once()
        (comment,) = self.comments(1)
        self.assertIn("検証の失敗", comment)
        self.assertIn("retry", comment)
        self.assertNotIn("output-of-the-test", comment)
        self.assertEqual(len(task["runs"]), 1)  # F04-6: no second try of the Worker

    def test_f03_3_a_pull_request_for_the_issue(self):
        seen = 'test -z "$CLAUDE_CODE_OAUTH_TOKEN" && ! grep -q sk-ant "$HOME"/.config/agent-dispatcher/claude-token && grep -q 1 work.txt'
        self.write_config(self.config + verify("tests", seen))
        self.github.add(1, title="題名\n1")
        self.until(1, "レビュー待ち")
        (pull,) = self.github.pulls
        self.assertEqual((pull["head"], pull["base"], pull["title"]), ("agent/issue-1", "main", "題名 1"))
        self.assertTrue(pull["body"].rstrip().endswith("Closes #1"))
        self.assertIn("| tests | 成功 |", pull["body"])
        self.assertNotIn("未確認", pull["body"])
        self.assertEqual(self.git("show", "agent/issue-1:work.txt"), "1\n")
        self.assertEqual(self.tasks()[1]["pull"].rsplit("/", 1)[1], str(pull["number"]))

    def test_f03_3_a_pull_request_for_a_sha256_repository(self):
        shutil.rmtree(self.origin)
        with mock.patch.dict(os.environ, GIT_DEFAULT_HASH="sha256"):
            self.make_origin()
        # An earlier version left an empty SHA-1 mirror behind, and a retry has to get past it.
        self.git("init", "--quiet", "--bare", "--object-format=sha1", str(self.state / "mirror.git"), cwd=self.home)
        self.github.add(1)
        self.until(1, "レビュー待ち")
        self.assertEqual(len(self.git("rev-parse", "agent/issue-1").strip()), 64)

    def test_f03_3_no_pull_request_without_changes(self):
        shells = {
            1: "true",
            2: COMMIT.format("x", "b.txt") + "; echo y > c.txt",
            3: "git switch --quiet main; " + COMMIT.format("x", "b.txt"),
        }
        for number in shells:
            self.github.add(number)
        self.behaviour({number: {"shell": shell} for number, shell in shells.items()})
        for number, reason in {1: "分かれたコミットがない", 2: "c.txt", 3: "agent/issue-3のブランチ"}.items():
            task = self.until(number, "失敗")
            self.assertEqual(task["kind"], "変更の不備")
            self.assertIn(reason, task["reason"])
        self.assertEqual((self.github.pulls, self.refs()), ([], {"main"}))

    def test_f03_4_and_f03_9_the_developer_sees_first_what_was_not_checked(self):
        extra = 'requirement_files = ["docs/requirements.md", "other.md"]\n'
        self.write_config(extra + self.config + verify("tests", "echo 'OK (skipped=3)' >&2", 'not_run = "skipped="'))
        self.github.add(1)
        shell = "mkdir docs; " + COMMIT.format("x", "docs/requirements.md")
        self.behaviour({1: {"shell": shell, "report": REPORT | {"unverified": ["実機では\n動かしていない"]}}})
        self.until(1, "レビュー待ち")
        body = self.github.pulls[0]["body"]
        top = body[: body.index("本文")]
        self.assertIn(
            "**未確認**\n> - 検証「tests」: 出力に`skipped=`がある\n> - Workerの報告: 実機では 動かしていない", top
        )
        self.assertIn("**要求を定めたファイルを変えています**\n> - `docs/requirements.md`\n", top)
        self.assertNotIn("other.md", body)
        self.assertNotIn("成功", body)
        self.assertEqual(body.count("Closes #1"), 1)

    def test_f03_5_a_decision_is_asked_once(self):
        self.github.add(1)
        self.behaviour({1: {"report": {"outcome": "needs_decision", "questions": ["Aですか", "Bですか"]}}})
        self.until(1, "判断待ち")
        for _ in range(3):
            self.once()
        (comment,) = self.comments(1)
        for part in ("> Aですか\n> Bですか", "判断待ち", "agent:ready"):
            self.assertIn(part, comment)
        self.assertEqual((self.github.pulls, self.writes()), ([], ["addComment"]))
        self.assertIsNone(self.store().records()[1].notice)
        # The answer reaches the next Worker, together with the question.
        self.github.comment(1, "Aです")
        self.github.unlabel(1)
        self.github.label(1)
        self.behaviour()
        self.until(1, "レビュー待ち")
        given = (self.state / "input/1/comments.md").read_text(encoding="utf-8")
        self.assertRegex(given, r"(?s)Dispatcher\(.*Aですか.*boss\(.*Aです$")

    def test_f03_6_one_pull_request_after_a_crash(self):
        found = {"type": "Bug", "title": "見つけた", "body": "x"}
        for number, (target, name) in enumerate(((workspace.Workspaces, "push"), (github.GitHub, "save_pull"),
                                                 (github.GitHub, "create_issues")), 1):  # fmt: skip
            with self.subTest(name):
                self.github.add(number)
                self.behaviour({number: {"report": {"follow_ups": [found | {"title": name}]}}})
                self.crash_after(target, name)
                self.assertEqual(self.tasks()[number]["state"], "公開中")
                self.until(number, "レビュー待ち")
                self.assertEqual([pull["head"] for pull in self.github.pulls].count(f"agent/issue-{number}"), 1)
                self.assertEqual([issue["title"] for issue in self.github.issues.values()].count(name), 1)

    def test_f04_11_one_comment_after_a_crash(self):
        self.github.add(1)
        self.behaviour({1: {"report": {"outcome": "failed", "summary": "できない"}}})
        self.crash_after(github.GitHub, "comment_once")
        for _ in range(2):
            self.once()
        self.assertEqual(len(self.comments(1)), 1)

    def test_f03_7_and_f04_13_until_the_developer_merges_or_closes(self):
        for number in (1, 2, 3):
            self.github.add(number)
        self.behaviour({3: {"shell": "true"}})
        self.until(3, "失敗")
        self.until(1, "レビュー待ち")
        self.until(2, "レビュー待ち")
        for _ in range(2):
            self.once()
        self.assertEqual([self.tasks()[n]["state"] for n in (1, 2)], ["レビュー待ち"] * 2)
        for request in self.github.requests:
            self.assertNotRegex(
                request["query"], r"(?i)\bmerge|enablePullRequestAutoMerge|addLabels|addPullRequestReview"
            )
        self.assertLessEqual(set(self.writes()), {"createPullRequest", "addComment"})
        pulls = {pull["head"]: pull for pull in self.github.pulls}
        pulls["agent/issue-1"]["state"], pulls["agent/issue-2"]["state"] = "MERGED", "CLOSED"
        self.github.close_issue(1)
        self.once()
        tasks = self.tasks()
        self.assertEqual(
            [(tasks[n]["state"], tasks[n]["kind"]) for n in (1, 2)],
            [("完了", None), ("停止", "PRがマージされずに閉じられた")],
        )
        self.assertEqual([path.name for path in (self.state / "work").iterdir()], ["3"])
        self.assertEqual(sorted(path.name for path in (self.state / "logs").iterdir()), ["1", "2", "3"])
        # A new approval goes on from the branch that is still there, and never overwrites it.
        before = self.git("rev-parse", "agent/issue-2").strip()
        self.github.unlabel(2)
        self.github.label(2)
        self.until(2, "レビュー待ち")
        self.assertIn(before, self.git("rev-list", "agent/issue-2"))
        self.assertEqual(
            [pull["state"] for pull in self.github.pulls if pull["head"] == "agent/issue-2"], ["CLOSED", "OPEN"]
        )

    def test_f03_8_found_issues(self):
        body = "### 起きたこと\n\n落ちる\n\n### 期待した動作\n\n落ちない"
        found = [{"type": "Bug", "title": f"課題{n}", "body": body} for n in range(1, 8)]
        self.github.add(1)
        self.github.add(2, title="課題2", ready_by=None)
        self.behaviour({1: {"report": {"follow_ups": found}}})
        self.until(1, "レビュー待ち")
        self.once()
        new = [issue for number, issue in self.github.issues.items() if number > 2]
        self.assertEqual([issue["title"] for issue in new], ["課題1", "課題3", "課題4", "課題5"])
        self.assertEqual({(issue["type"], tuple(issue["labels"])) for issue in new}, {("Bug", ())})
        self.assertTrue(new[0]["body"].startswith(body))
        self.assertIn("#1の作業中に、AIが見つけた課題", new[0]["body"])
        self.assertIn("- Bug: 課題6\n- Bug: 課題7", self.github.pulls[0]["body"])

    def test_f03_10_review_goes_on_in_the_same_pull_request(self):
        self.github.add(1)
        self.until(1, "レビュー待ち")
        (pull,) = self.github.pulls
        first = self.git("rev-parse", "agent/issue-1").strip()
        pull["body"] = pull["body"].replace("Closes #1", "開発者の追記\n\nCloses #1")
        pull["reviews"].append(self.github.text("全体に良い"))
        pull["reviews"].append(self.github.text("INJECTED", by="stranger"))
        pull["threads"].append(
            {"path": "work.txt", "line": 7, "isResolved": False, "comments": [self.github.text("名前を直す")]}
        )
        (self.origin / "a.txt").write_text("newer\n", encoding="utf-8")
        self.git("commit", "--quiet", "--all", "--message=newer main")
        self.github.unlabel(1)
        self.github.label(1)
        shell = "cat {0}/review.md; git show origin/main:a.txt; git merge --quiet origin/main; ".format(
            self.state / "input/1"
        )
        self.behaviour({1: {"shell": shell + COMMIT.format("again", "work.txt")}})
        self.once()
        self.until(1, "レビュー待ち")
        given = self.output(1, "shell")["stdout"]
        for part in ("boss(", "work.txt:7:\n\n名前を直す", "全体に良い", "1件ある", "newer"):
            self.assertIn(part, given)
        self.assertNotIn("INJECTED", given)
        self.assertEqual(len(self.github.pulls), 1)
        self.assertIn("開発者の追記", pull["body"])
        self.assertEqual(pull["body"].count("agent-dispatcher:begin"), 1)
        self.assertIn(first, self.git("rev-list", "agent/issue-1"))
        self.assertEqual(self.git("show", "agent/issue-1:work.txt"), "1\nagain\n")

    def test_f03_10_nothing_new(self):
        self.github.add(1)
        self.until(1, "レビュー待ち")
        self.github.unlabel(1)
        self.github.label(1)
        self.behaviour({1: {"shell": "true"}})
        self.once()
        self.assertIn("新しいコミットがない", self.until(1, "失敗")["reason"])

    def test_f03_10_a_rewritten_history_is_not_pushed(self):
        self.github.add(1)
        self.until(1, "レビュー待ち")
        before = self.git("rev-parse", "agent/issue-1")
        self.github.unlabel(1)
        self.github.label(1)
        self.behaviour({1: {"shell": "git commit --quiet --amend --message=other"}})
        self.once()
        self.assertIn("PRを作れない", self.until(1, "失敗")["reason"])
        self.assertEqual(self.git("rev-parse", "agent/issue-1"), before)

    def test_f03_11_workflows_that_changed_on_the_default_branch(self):
        self.refuse_other_workflows()
        self.github.add(1)
        self.once()
        self.new_main(workflow="new\n", a="newer\n")
        self.crash_after(workspace.Workspaces, "take_in")
        self.assertEqual(self.tasks()[1]["state"], "公開中")
        self.until(1, "レビュー待ち")
        first, last = self.verified()
        self.assertEqual(self.git("rev-parse", "agent/issue-1").strip(), last)  # what is published was verified
        self.assertIn(first, self.git("rev-list", last))
        self.assertEqual(self.git("diff", "--name-only", "main", last), "work.txt\n")
        self.assertEqual(len(self.tasks()[1]["runs"]), 1)  # without another Worker
        self.assertNotIn("要求を定めたファイル", self.github.pulls[0]["body"])

    def test_f03_11_a_conflict_goes_back_to_the_worker(self):
        self.refuse_other_workflows()
        self.github.add(1)
        self.once()
        self.new_main(workflow="new\n", work="other\n")
        task = self.until(1, "失敗")
        self.assertEqual((task["kind"], self.refs()), ("変更の不備", {"main"}))
        self.assertIn("取り込めない", task["reason"])
        self.behaviour({1: {"shell": 'test -z "$(git status --porcelain)" && git merge --quiet -X ours origin/main'}})
        self.command("retry", "1")
        self.until(1, "レビュー待ち")
        self.assertEqual(self.git("show", "agent/issue-1:work.txt"), "1\n")

    def test_f03_23_a_workflow_that_the_worker_changed(self):
        self.refuse_other_workflows()
        new, change = ".github/workflows/新しい.yml", COMMIT.format("x", WORKFLOW)
        cases = (
            (new, COMMIT.format("x", new)),
            (WORKFLOW, change),
            (WORKFLOW, f"git rm --quiet {WORKFLOW} && git commit --quiet --message=x"),
            (WORKFLOW, f"{change} && git revert --no-edit HEAD"),
            (WORKFLOW, f"git switch --quiet --create side && {change} && git switch --quiet - && {COMMIT.format('x', 'work.txt')} && "
                       "git merge --quiet --strategy=ours --message=both side"),
        )  # fmt: skip
        for number, _ in enumerate(cases, 1):
            self.github.add(number)
        self.behaviour({number: {"shell": shell} for number, (_, shell) in enumerate(cases, 1)})
        for number, (name, shell) in enumerate(cases, 1):
            with self.subTest(shell):
                task = self.until(number, "失敗", "レビュー待ち")
                self.assertEqual(task["kind"], "変更の不備")
                for text in (
                    name,
                    "要らないなら、`retry`する",
                    "要るなら、開発者が先に既定のブランチに入れてから、`retry`する",
                ):
                    self.assertIn(text, task["reason"])
                self.assertFalse((self.state / f"work/{number}/tmp/seen").exists())
                self.assertEqual(self.calls(number), 1)
        self.assertEqual(self.refs(), {"main"})

    def test_f06_3_only_the_branch_of_the_task(self):
        self.github.add(1)
        shell = (
            COMMIT.format("x", "b.txt") + "; git branch other; git tag v1; git remote set-url origin /tmp/elsewhere; "
            "git config push.default matching; git config remote.origin.push '+refs/heads/*:refs/heads/main'; "
            "git switch --quiet main; " + COMMIT.format("evil", "a.txt") + "; git switch --quiet agent/issue-1"
        )
        report = REPORT | {"pull_request": {"title": "--base main", "body": "main"}}
        self.behaviour({1: {"shell": shell, "report": report}})
        main = self.git("rev-parse", "main")
        self.until(1, "レビュー待ち")
        self.assertEqual(self.git("rev-parse", "main"), main)
        self.assertEqual((self.refs(), self.git("tag")), ({"main", "agent/issue-1"}, ""))

    def test_f06_3_a_link_to_another_repository_is_not_published(self):
        private = self.home / "private"
        self.git("clone", "--quiet", str(self.origin), str(private))
        self.git("switch", "--quiet", "--create", "agent/issue-1", cwd=private)
        (private / "a.txt").write_text("private\n", encoding="utf-8")
        self.git("commit", "--quiet", "--all", "--message=private", cwd=private)
        self.github.add(1)
        self.behaviour({1: {"shell": f"rm -rf .git && ln -s {private}/.git .git"}})
        self.assertEqual(self.until(1, "失敗")["kind"], "変更の不備")
        self.assertEqual(self.refs(), {"main"})


class BranchTest(Base):
    """What the tests of the branch agent/issue-1 share."""

    NAME = "agent/issue-1"

    def tip(self):
        return self.git("rev-parse", self.NAME).strip()

    def developer(self, shell):
        """Do something to the branch of the pull request, as on GitHub. Return its new last commit."""
        who = {
            f"GIT_{role}_{key}": value
            for role in ("AUTHOR", "COMMITTER")
            for key, value in (("NAME", "d"), ("EMAIL", "d@localhost"))
        }
        self.git("switch", "--quiet", self.NAME)
        subprocess.run(["bash", "-ec", shell], cwd=self.origin, env=os.environ | who, check=True, capture_output=True)
        self.git("switch", "--quiet", "main")
        return self.tip()

    def review(self):
        self.github.add(1)
        self.until(1, "レビュー待ち")

    def again(self, **todo):
        """Approve the task again, and start a Worker that does this."""
        self.behaviour({1: todo})
        self.github.unlabel(1)
        self.github.label(1)
        self.once()

    def retry(self, **todo):
        self.behaviour({1: todo})
        self.assertEqual(self.command("retry", "1")[0], 0)
        self.once()

    def prompt(self):
        return (self.state / "input/1/prompt.txt").read_text(encoding="utf-8")

    def assert_published(self, *commits):
        """The branch in the one pull request has these commits of the developer."""
        self.assertEqual([pull["head"] for pull in self.github.pulls], [self.NAME])
        published = self.git("rev-list", self.NAME).split()
        for commit in commits:
            self.assertIn(commit, published)

    def assert_refused(self, tip, *texts):
        """The task ended without a push."""
        task = self.until(1, "失敗")
        self.assertEqual((task["kind"], self.tip()), ("変更の不備", tip))
        for text in texts:
            self.assertIn(text, task["reason"])

    def update_branch(self, text="newer\n"):
        """Press "Update branch" after something changed on the default branch, and add a commit."""
        self.new_main(a=text)
        return self.developer("git merge --quiet --no-edit main; " + COMMIT.format("theirs", "b.txt"))


class MovedBranchTest(BranchTest):
    """F03-17 to F03-22: the branch of the pull request changed on GitHub."""

    def test_f03_17_the_worker_starts_from_what_is_on_github(self):
        self.write_config('requirement_files = ["a.txt"]\n' + self.config)
        self.review()
        first, tip = self.tip(), self.update_branch()
        self.again(shell="cat a.txt b.txt; " + COMMIT.format("again", "work.txt"))
        self.until(1, "レビュー待ち")
        self.assertEqual(self.output(1, "shell")["stdout"], "newer\ntheirs\n")
        self.assertNotIn("origin/agent/issue-1", self.prompt())
        self.assert_published(first, tip)
        self.assertEqual(self.git("show", f"{self.NAME}:work.txt"), "1\nagain\n")
        self.assertNotIn("要求を定めたファイル", self.github.pulls[0]["body"])

    def test_f03_17_a_commit_that_was_not_pushed_stays(self):
        self.review()
        self.again(shell=COMMIT.format("mine", "c.txt"), report={"outcome": "failed"})
        self.until(1, "失敗")
        tip = self.update_branch()
        self.retry(shell="cat a.txt b.txt c.txt; " + COMMIT.format("again", "work.txt"))
        self.until(1, "レビュー待ち")
        self.assertEqual(self.output(1, "shell")["stdout"], "newer\ntheirs\nmine\n")
        self.assert_published(tip)
        self.assertEqual(self.git("show", f"{self.NAME}:c.txt"), "mine\n")

    def test_f03_17_the_default_branch_is_not_checked_for_secrets(self):
        self.write_config('secret_patterns = ["corp-[0-9]{10}"]\n' + self.config)
        self.review()
        tip = self.update_branch("corp-1234567890\n")
        self.again()
        self.assertEqual(self.until(1, "レビュー待ち", "判断待ち")["state"], "レビュー待ち")
        self.assert_published(tip)

    def test_f06_5_a_secret_that_only_a_merge_adds(self):
        self.write_config('secret_patterns = ["corp-[0-9]{10}"]\n' + self.config)
        self.review()
        tip = self.tip()
        self.new_main(a="newer\n")
        self.again(shell="git merge --quiet --no-commit origin/main; printf 'x\\0 corp-1234567890' > b.txt; git add .; git commit --quiet --message=merge; "
                         "git rm --quiet b.txt; git commit --quiet --message=y")  # fmt: skip
        task = self.until(1, "判断待ち", "レビュー待ち")
        self.assertEqual((task["kind"], task["reason"], self.tip()), ("秘密らしい文字列", "設定の形式1: b.txt", tip))

    def test_f03_18_only_commits_from_github(self):
        self.review()
        tip = self.update_branch()
        self.again(shell="true")
        self.assert_refused(tip, "新しいコミットがない")

    def conflict(self):
        """Leave a commit and a file in the folder, and change the same line on GitHub."""
        self.review()
        self.again(shell=COMMIT.format("ours", "work.txt") + "; echo left > left.txt", report={"outcome": "failed"})
        self.until(1, "失敗")
        return self.developer(COMMIT.format("theirs", "work.txt"))

    def test_f03_19_the_worker_solves_a_conflict(self):
        tip = self.conflict()
        self.retry(shell="cat work.txt; git status --porcelain; git rev-parse origin/agent/issue-1; git add .; git commit --quiet --message=left; "
                         "git merge --quiet --strategy-option=ours --message=both origin/agent/issue-1 > ../tmp/merge")  # fmt: skip
        self.assertIn("origin/agent/issue-1", self.prompt())
        self.until(1, "レビュー待ち")
        self.assertEqual(self.output(1, "shell")["stdout"], f"1\nours\n?? left.txt\n{tip}\n")
        self.assert_published(tip)

    def test_f03_19_the_worker_leaves_a_conflict(self):
        tip = self.conflict()
        self.retry(shell="git add .; git commit --quiet --message=left")
        self.assert_refused(tip, "取り込めない", "retry")

    def test_f03_19_uncommitted_changes_in_the_way(self):
        self.review()
        self.again(shell="echo ours >> work.txt")
        self.until(1, "失敗")
        tip = self.developer(COMMIT.format("theirs", "work.txt"))
        self.retry(shell="cat work.txt; git status --porcelain; git commit --quiet --all --message=ours; "
                         "git merge --quiet --strategy-option=ours --message=both origin/agent/issue-1 > ../tmp/merge")  # fmt: skip
        self.assertIn("origin/agent/issue-1", self.prompt())
        self.until(1, "レビュー待ち")
        self.assertEqual(self.output(1, "shell")["stdout"], "1\nours\n M work.txt\n")
        self.assert_published(tip)

    def test_f03_19_a_merge_that_the_worker_did_not_finish(self):
        self.review()
        self.new_main(a="newer\n")
        self.again(shell="git merge --quiet --no-commit --no-ff origin/main", report={"outcome": "failed"})
        self.until(1, "失敗")
        tip = self.developer(COMMIT.format("theirs", "b.txt"))
        self.retry(shell="git rev-parse MERGE_HEAD; git commit --quiet --message=main; git merge --quiet --message=both origin/agent/issue-1; "
                         + COMMIT.format("again", "work.txt"))  # fmt: skip
        self.until(1, "レビュー待ち")
        self.assertEqual(self.output(1, "shell")["stdout"], self.git("rev-parse", "main"))
        self.assert_published(tip)

    def test_f03_20_the_branch_moves_while_the_worker_runs(self):
        self.write_config(self.config + verify("tests", "git rev-parse HEAD >> ../tmp/seen"))
        self.review()
        self.again(wait=True, shell=COMMIT.format("again", "work.txt"))
        tip = self.update_branch()
        self.let_end(1)
        self.crash_after(workspace.Workspaces, "take_in")
        self.assertEqual(self.tasks()[1]["state"], "公開中")
        self.until(1, "レビュー待ち")
        self.assert_published(tip)
        self.assertEqual(self.git("show", f"{self.NAME}:work.txt"), "1\nagain\n")
        self.assertEqual((len(self.verified()), self.verified()[-1], self.calls(1)), (3, self.tip(), 2))

    def test_f03_20_the_branch_moves_during_the_verification(self):
        self.write_config(
            self.config
            + verify("tests", "git rev-parse HEAD >> ../tmp/seen; while test -e ../tmp/hold; do sleep 0.1; done")
        )
        self.review()
        hold = self.state / "work/1/tmp/hold"
        hold.touch()
        self.again()
        self.until(1, "検証中")
        self.once()
        self.wait_for(lambda: len(self.verified()) == 2)
        tip = self.update_branch()
        hold.unlink()
        self.until(1, "レビュー待ち")
        self.assert_published(tip)
        self.assertEqual((self.verified()[-1], self.calls(1)), (self.tip(), 2))

    def test_f03_20_a_crash_between_two_records(self):
        self.write_config(self.config + verify("tests", "git rev-parse HEAD >> ../tmp/seen"))
        self.review()
        steps = {
            "move": lambda store, issue, state, *args, reason="", **kwargs: state is State.VERIFYING and reason,
            "note": lambda store, run, **values: values == {"commit": None},
        }
        for calls, (name, when) in enumerate(steps.items(), 2):
            with self.subTest(name):
                self.again(wait=True, shell=COMMIT.format(name, "work.txt"))
                tip = self.developer(COMMIT.format(name, "b.txt"))
                self.let_end(1)
                self.crash_after(Store, name, when)
                self.until(1, "レビュー待ち")
                self.assert_published(tip)
                self.assertEqual((self.verified()[-1], self.calls(1)), (self.tip(), calls))
                (self.state / "work/1/claude/go").unlink()

    def test_f03_20_the_branch_moves_right_after_the_push(self):
        self.github.add(1)
        self.crash_after(workspace.Workspaces, "push")
        tip = self.developer(COMMIT.format("theirs", "b.txt"))
        self.until(1, "レビュー待ち")
        self.assert_published(tip)
        self.assertEqual((self.tip(), self.calls(1)), (tip, 1))

    def test_f03_21_a_commit_that_is_gone_from_github(self):
        self.review()
        first, tip = self.tip(), self.developer("git commit --quiet --amend --message=theirs")
        steps = ("discard", "要確認", "retry", "Issueのコメント")
        self.again()
        self.assert_refused(tip, *steps)
        self.retry()
        self.assert_refused(tip, *steps)
        self.assertEqual(self.calls(1), 1)  # no Worker
        # Follow the steps.
        self.assertEqual(self.command("discard", "1")[0], 0)
        self.until(1, "要確認")
        self.retry(shell="git log --format=%s; " + COMMIT.format("again", "work.txt"))
        self.until(1, "レビュー待ち")
        self.assertEqual(self.output(1, "shell")["stdout"], "theirs\na\n")
        self.assert_published(tip)
        self.assertNotIn(first, self.git("rev-list", self.NAME))
        # The next approval goes on as usual.
        self.again(shell=COMMIT.format("more", "work.txt"))
        self.until(1, "レビュー待ち")
        self.assertEqual(self.git("show", f"{self.NAME}:work.txt"), "1\nagain\nmore\n")

    def test_f03_21_a_commit_that_goes_away_while_the_worker_runs(self):
        self.review()
        self.again(wait=True, shell=COMMIT.format("again", "work.txt"))
        tip = self.developer("git reset --quiet --hard HEAD~1")
        self.let_end(1)
        self.assert_refused(tip, "discard", "要確認", "retry", "Issueのコメント")

    def test_f03_21_a_commit_that_was_taken_in_and_then_goes_away(self):
        self.review()
        self.developer(COMMIT.format("theirs", "b.txt"))
        self.again(shell="cat b.txt", report={"outcome": "failed"})
        self.until(1, "失敗")
        self.assertEqual(self.output(1, "shell")["stdout"], "theirs\n")
        tip = self.developer("git reset --quiet --hard HEAD~1")
        self.retry(shell=COMMIT.format("again", "work.txt"))
        self.assert_refused(tip, "discard", "要確認", "retry", "Issueのコメント")

    def test_f03_21_a_commit_that_the_worker_took_in_and_then_goes_away(self):
        self.write_config(self.config + verify("tests", "test ! -e bad.txt"))
        self.conflict()
        self.retry(shell="rm left.txt; git merge --quiet --strategy-option=ours --message=both origin/agent/issue-1 > ../tmp/merge; "
                         + COMMIT.format("x", "bad.txt"))  # fmt: skip
        self.assertIn("tests", self.until(1, "失敗")["reason"])
        tip = self.developer("git reset --quiet --hard HEAD~1")
        self.retry(shell="git rm --quiet bad.txt; git commit --quiet --message=good")
        self.assert_refused(tip, "discard", "要確認", "retry", "Issueのコメント")

    def test_f03_22_an_interrupted_session(self):
        self.review()
        limit = {"error": "limit reached", "error_type": "rate_limit_error", "rejected": {}}
        self.again(shell="echo half > c.txt", **limit)
        self.until(1, "利用制限待ち")
        tip = self.developer(COMMIT.format("theirs", "b.txt"))
        self.behaviour({1: {"shell": "ls; git add .; git commit --quiet --message=whole"}})
        self.command("resume")
        self.until(1, "レビュー待ち")
        self.assertEqual(self.output(1, "shell")["stdout"], "a.txt\nc.txt\nwork.txt\n")
        arguments = (self.state / "work/1/claude/arguments").read_text(encoding="utf-8").splitlines()
        self.assertEqual(["--resume" in line for line in arguments], [False, False, True])
        self.assert_published(tip)
        self.assertEqual(self.git("show", f"{self.NAME}:c.txt"), "half\n")


class WorkflowTest(BranchTest):
    """F02-12, F03-24 and F03-25: how a task gets rid of a workflow, and what does not count as its change."""

    EXCEPTION = "まだpushしていないコミットに限り"

    def setUp(self):
        super().setUp()
        self.refuse_other_workflows()

    def fail_with_a_workflow(self):
        self.github.add(1)
        self.behaviour({1: {"shell": COMMIT.format("x", WORKFLOW)}})
        self.once()
        self.assertNotIn(self.EXCEPTION, self.prompt())
        self.assertIn(WORKFLOW, self.until(1, "失敗")["reason"])

    def published_files(self):
        """Return the files that the commits of the branch changed, each commit for itself."""
        return set(self.git("log", "--format=", "--name-only", f"main..{self.NAME}").split())

    def test_f03_24_the_change_is_not_needed(self):
        self.fail_with_a_workflow()
        self.retry(shell="git revert --no-edit HEAD")  # not enough, because the first commit still has it
        self.assertIn(WORKFLOW, self.until(1, "失敗")["reason"])
        self.retry(shell="git reset --quiet --hard HEAD~2; " + COMMIT.format("again", "work.txt"))
        self.until(1, "レビュー待ち")
        self.assertEqual((self.verified(), self.published_files()), ([self.tip()], {"work.txt"}))

    def test_f03_24_the_developer_puts_the_change_into_the_default_branch(self):
        self.fail_with_a_workflow()
        self.new_main(workflow="old\nx\n")
        self.retry(
            shell="git reset --quiet --hard HEAD~1; git merge --quiet origin/main; "
            + COMMIT.format("again", "work.txt")
        )
        self.until(1, "レビュー待ち")
        self.assertEqual((self.verified(), self.published_files()), ([self.tip()], {"work.txt"}))
        self.assertEqual(self.git("show", f"{self.NAME}:{WORKFLOW}"), "old\nx\n")

    def test_f02_12_the_worker_hears_what_to_remove(self):
        self.write_config(self.config + "task_minutes = 1\n" + verify("tests", "true"))
        self.fail_with_a_workflow()
        self.retry(shell="true", sleep=120)
        prompts = [self.prompt()]
        self.assertEqual(self.until(1, "失敗", seconds=120)["kind"], "時間切れ")
        self.retry(shell="git reset --quiet --hard HEAD~1; " + COMMIT.format("again", "work.txt"))
        prompts.append(self.prompt())
        for prompt in prompts:
            self.assertIn(f"変えたので失敗しました: {WORKFLOW}\n", prompt)
            self.assertIn(self.EXCEPTION, prompt)
        self.until(1, "レビュー待ち")
        self.again()
        self.assertIn("この作業は続きです", self.prompt())
        self.assertNotIn(self.EXCEPTION, self.prompt())

    def test_f02_12_a_new_folder_has_nothing_to_remove(self):
        self.fail_with_a_workflow()
        self.assertEqual(self.command("discard", "1")[0], 0)
        self.behaviour({1: {"report": {"outcome": "failed"}}})
        self.until(1, "失敗")
        self.retry()
        self.assertNotIn(self.EXCEPTION, self.prompt())

    def test_f03_25_workflows_that_came_from_github(self):
        self.review()
        (
            self.origin / ".git/hooks/update"
        ).unlink()  # the developer has the permission, so the branch may differ from main
        self.new_main(workflow="new\n")
        tip = self.developer(COMMIT.format("theirs", ".github/workflows/other.yml"))
        self.again(shell="git merge --quiet --message=main origin/main; " + COMMIT.format("again", "work.txt"))
        self.until(1, "レビュー待ち")
        self.assert_published(tip)
        self.assertEqual((len(self.verified()), self.verified()[-1]), (2, self.tip()))
        self.assertEqual(self.git("show", f"{self.NAME}:{WORKFLOW}"), "new\n")

    def test_f03_25_a_merge_with_a_content_of_its_own(self):
        self.review()
        tip = self.tip()
        self.new_main(workflow="new\n")
        self.again(
            shell=f"git merge --quiet --no-commit --no-ff origin/main; echo mine > {WORKFLOW}; git commit --quiet --all --message=both"
        )
        self.assert_refused(tip, WORKFLOW)
        self.assertEqual(len(self.verified()), 1)


class SecondRunTest(Base):
    """F03-12 to F03-16: a verification command that failed runs once more."""

    COUNT = "echo x >> ../tmp/{0}; "
    FIRST = "test $(wc -l < ../tmp/{0}) = 1"

    def ran(self, name, number=1):
        """Return how often a command ran. It counts in a file outside of the repository."""
        return len((self.state / f"work/{number}/tmp/{name}").read_text(encoding="utf-8").splitlines())

    def flaky(self, name="flaky", then=""):
        return verify(
            name,
            f"{self.COUNT.format(name)}if {self.FIRST.format(name)}; then echo first-output; exit 3; fi; echo second-output{then}",
        )

    def test_f03_12_and_f03_13_passed_on_the_second_run(self):
        self.write_config(self.config + self.flaky() + verify("steady", self.COUNT.format("steady")))
        self.github.add(1)
        task = self.until(1, "レビュー待ち")
        self.assertEqual((self.ran("flaky"), self.ran("steady"), self.calls(1), len(task["runs"])), (2, 1, 1, 1))
        body = self.github.pulls[0]["body"]
        top = body[: body.index("agent-dispatcher:end")]
        self.assertIn("**1回目に失敗し、やり直しで通った検証**\n> - flaky: 1回目は終了コード3\n", top)
        self.assertNotIn("steady: 1回目", body)
        self.assertNotIn("未確認", body)
        self.assertIn("検証「flaky」: やり直しで成功、1回目は終了コード3", self.command("status", "1")[1])
        self.assertNotIn("steady", self.command("status", "1")[1])
        logs = self.command("logs", "1")[1]
        self.assertLess(logs.index("first-output"), logs.index("second-output"))

    def test_f03_12_failed_twice(self):
        self.write_config(
            self.config
            + self.flaky("other")
            + verify("broken", self.COUNT.format("broken") + "exit $(wc -l < ../tmp/broken)")
        )
        self.github.add(1)
        task = self.until(1, "失敗")
        self.assertEqual(
            (task["kind"], task["reason"]), ("検証の失敗", "broken(1回目: 終了コード1、2回目: 終了コード2)")
        )
        for _ in range(3):
            self.once()
        self.assertEqual((self.ran("broken"), self.calls(1)), (2, 1))
        self.assertEqual((self.github.pulls, self.refs()), ([], {"main"}))
        self.assertIn("検証「other」: やり直しで成功、1回目は終了コード3", self.command("status", "1")[1])

    def test_f03_13_not_checked_on_the_second_run(self):
        self.write_config(self.config + self.flaky(then=" skipped=1") + 'not_run = "skipped="\n')
        self.github.add(1)
        self.until(1, "レビュー待ち")
        body = self.github.pulls[0]["body"]
        self.assertIn("検証「flaky」: 出力に`skipped=`がある", body)
        self.assertIn("flaky: 1回目は終了コード3", body)
        self.assertIn("検証「flaky」: やり直しで未確認、1回目は終了コード3", self.command("status", "1")[1])

    def test_f03_14_the_second_run_sees_the_commit(self):
        spoil = "echo spoiled > a.txt; git add a.txt; echo y > new.txt; mkdir -p build sub; echo z > build/kept; git init --quiet sub; exit 1"
        clean = 'test "$(cat a.txt)" = a && test ! -e new.txt && test ! -e sub && test -e build/kept'
        command = f"{self.COUNT.format('all')}if {self.FIRST.format('all')}; then {spoil}; fi; {clean}"
        self.write_config(self.config + verify("snapshots", command))
        self.github.add(1)
        self.behaviour({1: {"shell": COMMIT.format("build", ".gitignore")}})
        self.until(1, "レビュー待ち")
        self.assertEqual(self.ran("all"), 2)

    def test_f03_14_no_second_run_when_the_folder_cannot_be_restored(self):
        self.write_config(self.config + verify("tests", self.COUNT.format("all") + "touch .git/index.lock; exit 1"))
        self.github.add(1)
        task = self.until(1, "失敗")
        self.assertEqual((task["kind"], self.ran("all")), ("検証の失敗", 1))
        self.assertIn("tests(終了コード1。作業領域をコミットの内容に戻せず、やり直していない)", task["reason"])

    def crash_in_the_second_run(self):
        """Let the Dispatcher die right after it started the second run of a command that always fails."""
        self.write_config(self.config + verify("tests", self.COUNT.format("all") + "sleep 1; exit 1"))
        self.github.add(1)
        self.until(1, "検証中")
        self.wait_for(lambda: not self.is_active(1))
        original = worker.Workers.launch_check

        def crashing(*args, **kwargs):
            original(*args, **kwargs)
            raise KeyboardInterrupt

        with mock.patch.object(worker.Workers, "launch_check", crashing), self.assertRaises(KeyboardInterrupt):
            for _ in range(10):
                self.once()

    def test_f03_15_a_crash_in_the_second_run(self):
        self.crash_in_the_second_run()
        self.until(1, "失敗")
        self.assertEqual(self.ran("all"), 2)

    def test_f03_15_a_second_run_without_a_result_does_not_count(self):
        self.crash_in_the_second_run()
        self.wait_for(lambda: not self.is_active(1))
        max(
            (self.state / "logs/1").rglob("end"), key=lambda path: path.stat().st_mtime
        ).unlink()  # as after a loss of power
        self.assertIn("2回目: 終了コード1", self.until(1, "失敗")["reason"])
        self.assertEqual(self.ran("all"), 3)

    def test_f03_16_no_second_run_after_a_limit(self):
        eat = "python3 -c \"b'x' * (3 << 30)\""
        self.write_config(self.config + "memory_gb = 1\ntask_minutes = 1\n" + verify(
            "tests", f"{self.COUNT.format('all')}case $(git symbolic-ref HEAD) in */issue-1) sleep 600;; *) {eat};; esac"))  # fmt: skip
        self.github.add(1)
        self.github.add(2)
        self.assertEqual(self.until(2, "失敗")["reason"], "tests(メモリ不足)")
        self.assertEqual(self.until(1, "失敗", seconds=120)["reason"], "tests(時間切れ)")
        self.assertEqual((self.ran("all", 1), self.ran("all", 2)), (1, 1))


class SecretTest(Base):
    def test_f06_5_secrets_do_not_leave_the_computer(self):
        token, own = "ghp_" + "a1B2" * 10, "corp-1234567890"
        self.write_config('secret_patterns = ["corp-[0-9]{10}"]\n' + self.config)
        body = {"title": "t", "body": f"see {token}"}
        cases = {
            1: ({"shell": COMMIT.format(token, "b.txt")}, "GitHubのトークン: b.txt"),
            2: ({"shell": COMMIT.format("x", "b.txt"), "report": {"pull_request": body}}, "GitHubのトークン: PRの本文"),
            3: ({"report": {"follow_ups": [{"type": "Bug", "title": "t", "body": own}]}}, "設定の形式1: 見つけた課題1"),
            4: (
                {"shell": f"echo x > b.txt; git add .; git commit --quiet --message='{own}'"},
                "設定の形式1: コミットの説明",
            ),
            # Taken out again by a second commit, but still in the history. Binary, so that a normal diff does not show it.
            5: (
                {
                    "shell": f"printf 'x\\0 {self.claude_token}0000000000' > b.txt; git add .; git commit -qm x; "
                    "git rm -q b.txt; git commit -qm y"
                },
                "Dispatcherの認証情報: b.txt",
            ),  # fmt: skip
            6: ({"shell": f"printf 'x\\r{own}\\n' > b.txt; git add .; git commit -qm x"}, "設定の形式1: b.txt"),
        }
        self.behaviour({number: todo for number, (todo, _) in cases.items()})
        for number, (_, reason) in cases.items():
            self.github.add(number)
            with self.subTest(number):
                task = self.until(number, "判断待ち", "レビュー待ち")
                self.assertEqual((task["state"], task["kind"]), ("判断待ち", "秘密らしい文字列"))
                self.assertIn(reason, task["reason"].splitlines())
        sent = json.dumps(self.github.requests, ensure_ascii=False)
        logs = b"".join(path.read_bytes() for path in (self.state / "logs").rglob("*") if path.is_file())
        for secret in (token, own, self.claude_token):
            self.assertNotIn(secret, sent)
            self.assertNotIn(secret.encode(), logs)
        self.assertIn("伏せた文字列: GitHubのトークン", logs.decode())
        self.assertEqual((self.refs(), self.github.pulls), ({"main"}, []))

    def test_f06_5_a_secret_in_the_reason(self):
        token = "ghp_" + "a1B2" * 10
        self.github.add(1)
        self.behaviour({1: {"shell": COMMIT.format("x", "b.txt") + f"; touch {token}"}})
        self.until(1, "失敗")
        (comment,) = self.comments(1)
        self.assertIn("変更が1件残っている: [伏せた文字列: GitHubのトークン]", comment)


class TextTest(unittest.TestCase):
    report = REPORT | {"unverified": [], "follow_ups": []}

    def test_nothing_configured_counts_as_not_checked(self):
        self.assertIn("検証コマンドが1つも設定されていない", pull_section(self.report, [], []))

    def test_closing_words(self):
        for text, added in {"Fixes #7": False, "resolves: #7": False, "Closes #77": True, "#7": True}.items():
            with self.subTest(text):
                body = pull_body(7, self.report | {"pull_request": {"title": "t", "body": text}}, "S")
                self.assertEqual(body.endswith(f"{text}\n\nCloses #7"), added)

    def test_a_long_text_fits(self):
        report = self.report | {"pull_request": {"title": "t", "body": "あ" * 100_000}}
        self.assertLess(len(pull_body(7, report, "S")), 65536)

    def test_folders_of_this_computer(self):
        work = publish.Path.home() / ".local/state/x/work/1"
        self.assertEqual(
            publish.public(f"{work}/repo/a.py と {work}/tmp と {publish.Path.home()}/b", work),
            "a.py と (作業領域)/tmp と ~/b",
        )


if __name__ == "__main__":
    unittest.main()
