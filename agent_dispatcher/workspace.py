"""Make a separate copy of the repository for each task."""

import base64
import os
import shlex
import shutil
import subprocess
import time
from itertools import groupby

from agent_dispatcher.tasks import branch_name

TIMEOUT = 300
BUNDLE_BYTES = 500_000_000
WORKFLOWS = ".github/workflows"  # without the permission for workflows, GitHub refuses a push that changes them
SAFE_GIT = (
    "git -c core.fsmonitor=false -c core.hooksPath=/dev/null"  # for a folder that belongs to a Worker, in the sandbox
)


class WorkspaceError(Exception):
    """Git cannot do it. A transient error can go away by itself."""

    def __init__(self, text, transient=False):
        super().__init__(text)
        self.transient = transient


class ChangesError(Exception):
    """The Worker did not leave changes that can become a pull request."""


NETWORK = (
    "Could not resolve",
    "unable to access",
    "Connection",
    "timed out",
    "early EOF",
    "RPC failed",
    "returned error: 5",
)


def fetch_news(news):
    """Return the shell command that brings the newer commits of the default branch and of the task's branch into the folder of a task."""
    news = shlex.quote(str(news))
    return f"if [ -e {news} ]; then {SAFE_GIT} fetch --quiet {news} '+refs/heads/*:refs/remotes/origin/*' '+refs/github/*:refs/remotes/origin/{branch_name('*')}' || exit 1; fi"


def restore(commit):
    """Return the shell command that puts the folder of a task back to a commit. What Git ignores stays."""
    return f"cd repo && {SAFE_GIT} reset --quiet --hard {commit} && {SAFE_GIT} clean --quiet -ffd"  # twice f: also other repositories


def git(*args, token=None):
    """Run git without the settings, credentials, and hooks of the user."""
    env = {
        "PATH": os.environ["PATH"], "HOME": "/nonexistent", "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
    }  # fmt: skip
    if token:  # in the environment, because other users can read the arguments of a program
        login = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {login}",
        }  # fmt: skip
    try:
        done = subprocess.run(["git", *map(str, args)], env=env, capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise WorkspaceError(f"git {args[0]}が{TIMEOUT}秒で終わりません", True) from None
    # Not text=True, because that makes a new line out of each carriage return in a file.
    output, errors = done.stdout.decode(errors="replace"), done.stderr.decode(errors="replace")
    if done.returncode:
        words = [str(word) for word in args if not str(word).startswith("-")]
        command = next((word for word in words if word in ("init", "fetch", "clone", "push", "bundle")), words[0])
        refused = "returned error: 4" in errors
        transient = not refused and any(text in errors for text in NETWORK)
        raise WorkspaceError(f"git {command}が失敗しました: {errors.strip()[-300:]}", transient)
    return output


def added(patch):
    """Yield (place, text) for the name of each file and for each added line of a patch."""
    place, header = "?", False
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            place, header = line.removeprefix("diff --git "), True
        elif header and line.startswith("+++ "):
            place, header = line[4:].removeprefix("b/"), False
            yield "ファイル名", place
        elif line.startswith("+"):
            yield place, line[1:]


class Workspaces:
    """The mirror has these refs for the task N:

    refs/github/N: its branch on GitHub, at the last look
    refs/pushed/N: the last commit on GitHub that the folder had too
    refs/made/N: the default branch when the folder was made
    refs/base/N: the newest default branch that the task can know
    refs/taken/N: what the Worker left, when the Dispatcher last took it out of this folder
    """

    def __init__(self, config, token):
        self.token = token
        self.url = os.environ.get("AGENT_DISPATCHER_GIT", f"https://github.com/{config.repository}.git")
        self.public_url = f"https://github.com/{config.repository}.git"
        self.mirror = config.state_dir / "mirror.git"
        self.work = config.state_dir / "work"

    def folder(self, number):
        return self.work / str(number)

    def in_mirror(self, *args, **options):
        return git("-C", self.mirror, *args, **options)

    def commit(self, ref):
        """Return the commit of a ref in the mirror, or None."""
        return self.in_mirror("for-each-ref", "--format=%(objectname)", ref).strip() or None

    def contains(self, commit, other):
        """Return whether a commit of the mirror has another one in its history."""
        return not self.in_mirror("rev-list", "--max-count=1", other, f"^{commit}")

    def prepare(self, number, default_branch, branches, news):
        """Return the folder of a task. An existing one keeps its work, and news gets the newer commits for it. Raises ChangesError."""
        folder = self.folder(number)
        if not self.mirror.exists() or not self.in_mirror("for-each-ref", "--count=1"):
            self._make_mirror(default_branch)
        now = self._fetch(number, default_branch, branches)
        if folder.exists():
            self._refuse_rewritten(number)
            self._write_news(number, default_branch, news)
        else:
            news.unlink(missing_ok=True)
            self._make(folder, number, default_branch)
            self.in_mirror("update-ref", f"refs/made/{number}", now)
        self.in_mirror("update-ref", f"refs/base/{number}", now)
        return folder

    def _make_mirror(self, default_branch):
        """Make an empty mirror. Git cannot fetch between SHA-1 and SHA-256, so it gets the format of the repository."""
        found = git("ls-remote", self.url, f"refs/heads/{default_branch}", token=self.token)
        kind = "sha256" if len(found.split("\t")[0]) == 64 else "sha1"
        shutil.rmtree(self.mirror, ignore_errors=True)
        git("init", "--quiet", "--bare", "--template=", f"--object-format={kind}", self.mirror)

    def _fetch(self, number, default_branch, branches):
        """Look at the default branch and the branch of a task on GitHub. Return the commit of the default branch."""
        default, name, github = f"refs/heads/{default_branch}", branch_name(number), f"refs/github/{number}"
        wanted = [f"+{default}:{default}"]
        if name in branches:
            wanted.append(f"+refs/heads/{name}:{github}")
        else:
            self.in_mirror("update-ref", "-d", github)
        self.in_mirror("fetch", "--quiet", "--no-tags", self.url, *wanted, token=self.token)
        return self.commit(default)

    def _refuse_rewritten(self, number):
        """Raise ChangesError when a commit that the folder has is gone from GitHub. A push would bring it back."""
        github, pushed = self.commit(f"refs/github/{number}"), self.commit(f"refs/pushed/{number}")
        if github and pushed and not self.contains(github, pushed):
            raise ChangesError(
                f"GitHubの{branch_name(number)}の履歴が書き換えられ、作業領域にあるコミットが消えている(force pushなど)。"
                "GitHubの内容から続けるには、`discard`し、要確認になってから`retry`する。作業領域の変更は消える。"
                "PRの番号も忘れるので、対応してほしいレビューの指摘は、`retry`の前にIssueのコメントに書く"
            )

    def _write_news(self, number, default_branch, news):
        """Write what is new on GitHub since the folder was made. Git must not run there outside the sandbox."""
        news.unlink(missing_ok=True)
        made = self.commit(f"refs/made/{number}")
        refs = [ref for ref in (f"refs/heads/{default_branch}", f"refs/github/{number}")
                if self.commit(ref) and not self.contains(made, ref)]  # fmt: skip
        if refs:
            self.in_mirror("bundle", "create", "--quiet", news, *refs, f"^{made}")

    def _make(self, folder, number, default_branch):
        """Make the folder of a task. It goes on with what is on GitHub, because the branch there is never overwritten."""
        name, pushed = branch_name(number), f"refs/pushed/{number}"
        github = self.commit(f"refs/github/{number}")
        self.in_mirror("update-ref", "-d", f"refs/taken/{number}")
        self.in_mirror("update-ref", *([pushed, github] if github else ["-d", pushed]))
        new = self.work / f"{number}.new"  # a half-made folder never gets the final name
        shutil.rmtree(new, ignore_errors=True)
        for part in ("tmp", "cache", "claude"):
            (new / part).mkdir(parents=True)
        repo = new / "repo"
        git("clone", "--quiet", "--no-hardlinks", "--template=", "--branch", default_branch, self.mirror, repo)
        if github:
            git("-C", repo, "fetch", "--quiet", "--no-tags", "origin", f"{pushed}:refs/heads/{name}")
        git("-C", repo, "remote", "set-url", "origin", self.public_url)
        git("-C", repo, "config", "user.name", "Agent Dispatcher")
        git("-C", repo, "config", "user.email", "agent-dispatcher@localhost")
        git("-C", repo, "switch", "--quiet", *([] if github else ["--create"]), name)
        new.rename(folder)

    def _merge(self, number, commit, what, news, run_inside):
        """Merge a commit into the branch of a task, in the sandbox. Safe to repeat. Return False when the folder stayed as it was."""
        branch, safe = f"refs/heads/{branch_name(number)}", SAFE_GIT
        return (
            run_inside(f"""cd repo || exit 1
{fetch_news(news)}
{safe} merge-base --is-ancestor {commit} {branch} && exit 0
test "$({safe} symbolic-ref HEAD)" = {branch} && test ! -e "$({safe} rev-parse --git-path MERGE_HEAD)" || exit 1
{safe} merge --quiet -m {shlex.quote(f"Merge {what}")} {commit} || {{ {safe} merge --abort; exit 1; }}""")
            is not None
        )

    def catch_up(self, number, news, run_inside):
        """Bring the folder up to the branch on GitHub. Return False when Git cannot do it."""
        github, pushed = self.commit(f"refs/github/{number}"), f"refs/pushed/{number}"
        if not github or github == self.commit(pushed):
            return True
        if not self._merge(number, github, f"{branch_name(number)} of GitHub", news, run_inside):
            return False
        self.in_mirror("update-ref", pushed, github)
        return True

    def take(self, number, run_inside, has_pull):
        """Copy the commits of a Worker into the mirror, and return the last one. Raises ChangesError.

        Everything that reads the folder runs in the sandbox: the Worker could have made .git a link to another repository.
        """
        name, safe = branch_name(number), SAFE_GIT
        state = run_inside(
            f'cd repo && test "$({safe} symbolic-ref HEAD)" = refs/heads/{name} && {safe} status --porcelain | head -n 1000'
        )
        if state is None:
            raise ChangesError(f"作業領域が、{name}のブランチのGitリポジトリではない")
        changed = state.decode(errors="replace").splitlines()
        if changed:
            raise ChangesError(
                f"コミットしていない変更が{len(changed)}件残っている: {'、'.join(line[3:] for line in changed[:5])}"
            )
        base, taken = self.commit(f"refs/base/{number}"), f"refs/taken/{number}"
        count = run_inside(f"cd repo && {safe} rev-list --count {base}..{name}")
        if count is None or count.strip() == b"0":
            raise ChangesError("既定のブランチから分かれたコミットがない")
        content = run_inside(f"cd repo && {safe} bundle create --quiet - {name} ^{base} | head -c {BUNDLE_BYTES}")
        bundle = self.mirror.parent / f"{number}.bundle"
        try:
            bundle.write_bytes(content or b"")
            self.in_mirror(
                "-c", "fetch.fsckObjects=true", "fetch", "--quiet", "--no-tags", bundle, f"+refs/heads/{name}:{taken}"
            )
        except WorkspaceError as error:
            raise ChangesError(f"コミットを取り出せない: {error}") from None
        finally:
            bundle.unlink(missing_ok=True)
        commit, pushed, github = self.commit(taken), f"refs/pushed/{number}", self.commit(f"refs/github/{number}")
        on_github = [f"^{old}" for old in (self.commit(pushed), github) if old]
        if has_pull and not self.in_mirror("rev-list", "--max-count=1", commit, *on_github):
            raise ChangesError("前のPRから、新しいコミットがない")
        if github and self.contains(commit, github):
            self.in_mirror("update-ref", pushed, github)
        return commit

    def own_workflows(self, number: int) -> list[str]:
        """Return the workflows that the last commits of a Worker change, also when a later commit takes the change back.

        What came from GitHub does not count. A merge counts when its content differs from all of its parents.
        """
        taken = self.commit(f"refs/taken/{number}")
        if not taken:
            return []
        known = [
            commit
            for commit in map(self.commit, (f"refs/{kind}/{number}" for kind in ("base", "github", "pushed")))
            if commit
        ]
        # --full-history, because Git leaves out a side branch when the merge dropped its change.
        found = self.in_mirror("log", "--full-history", "-c", "--name-only", "--no-renames", "--format=", "-z",
                               taken, *(f"^{commit}" for commit in known), "--", WORKFLOWS)  # fmt: skip
        return sorted({name for name in found.split("\0") if name})

    def refuse_workflows(self, number: int) -> None:
        """Raise ChangesError when GitHub would refuse the commits that take() returned."""
        names = self.own_workflows(number)
        if names:
            raise ChangesError(
                f"GitHubがpushを断るワークフローの変更が、コミットにある(後で元に戻していても断られる): {'、'.join(names)}。"
                "この変更が要らないなら、`retry`する。Workerが変更を除く。"
                "要るなら、開発者が先に既定のブランチに入れてから、`retry`する。Workerが自分の変更を除き、既定のブランチを取り込む"
            )

    def behind(self, number, commit, default_branch, branches):
        """Look at GitHub, and return the branch that has to be merged before a commit can be pushed, or None. Raises ChangesError."""
        now = self._fetch(number, default_branch, branches)
        self._refuse_rewritten(number)
        github, pushed = self.commit(f"refs/github/{number}"), self.commit(f"refs/pushed/{number}")
        if github and self.contains(github, commit):
            return None
        # Without the pushed commit, the Worker rewrote the history. A merge would hide that, and the push refuses it.
        if github and pushed and self.contains(commit, pushed) and not self.contains(commit, github):
            return branch_name(number)
        return default_branch if self._has_old_workflows(commit, now) else None

    def _has_old_workflows(self, commit, now):
        """Return whether the workflows changed on the default branch, but not in this task.

        Without the permission for workflows, GitHub refuses a branch with a workflow that no other branch has in this version.
        """
        differs = [self.in_mirror("diff", "--name-only", "--no-renames", between, "--", WORKFLOWS)
                   for between in (f"{now}..{commit}", f"{now}...{commit}")]  # fmt: skip
        return bool(differs[0]) and not differs[1]

    def take_in(self, number, default_branch, what, news, run_inside):
        """Merge the branch that behind() returned into the branch of a task. Safe to repeat. Raises ChangesError when Git cannot do it."""
        now = self.commit(f"refs/heads/{default_branch}")
        commit = now if what == default_branch else self.commit(f"refs/github/{number}")
        self._write_news(number, default_branch, news)
        if not self._merge(number, commit, what if what == default_branch else f"{what} of GitHub", news, run_inside):
            raise ChangesError(f"GitHubで進んだ{what}を取り込めない(競合など)。`retry`すると、Workerが取り込む")
        self.in_mirror("update-ref", f"refs/base/{number}", now)

    def changed_files(self, number, commit):
        """Return the files that differ from where the branch began."""
        found = self.in_mirror("diff", "--name-only", "--no-renames", "-z", f"refs/base/{number}...{commit}")
        return [name for name in found.split("\0") if name]

    def added_lines(self, number, commit):
        """Yield (place, text) of everything that the commits would publish."""
        names = self.in_mirror("log", "--format=%an %ae %cn %ce%n%B", f"refs/base/{number}..{commit}")
        yield "コミットの説明", names
        # --text, because a file could call itself binary to hide its content.
        log = self.in_mirror("log", "--format=commit %H %P", "--patch", "-m", "--text", "--no-ext-diff", "--no-textconv", "--no-color",
                             "--no-renames", "--unified=0", f"refs/base/{number}..{commit}")  # fmt: skip
        # No line of a patch begins with a "c".
        for commit_and_parents, patches in groupby(
            f"\n{log}".split("\ncommit ")[1:], lambda text: text.partition("\n")[0]
        ):
            first, *others = [list(added(patch)) for patch in patches]
            # A merge has a patch for each parent that it differs from. What a parent has too, such as the default branch, is not new.
            if len(others) + 1 < len(commit_and_parents.split()) - 1:
                continue
            for other in map(set, others):
                first = [line for line in first if line in other]
            for place, lines in groupby(first, lambda line: line[0]):
                yield place, "\n".join(text for _, text in lines)

    def push(self, number, commit, default_branch):
        """Push one commit to the branch of a task. Never overwrites, and never touches another branch."""
        name = branch_name(number)
        if name == default_branch:
            raise WorkspaceError("既定のブランチにはpushしません")
        github = self.commit(f"refs/github/{number}")
        if not github or not self.contains(
            github, commit
        ):  # after a crash, the developer may already have added commits to it
            self.in_mirror("push", "--quiet", self.url, f"{commit}:refs/heads/{name}", token=self.token)
        self.in_mirror("update-ref", f"refs/pushed/{number}", commit)

    def remove(self, number):
        """Delete the folder of a task. After a crash in the middle, the rest goes with the next one."""
        folder = self.folder(number)
        if folder.exists():
            folder.rename(self.work / f"{number}.{time.time_ns()}.old")
        for old in self.work.glob("*.old") if self.work.exists() else ():
            shutil.rmtree(old, onexc=force)


def force(function, path, error):
    """The Worker can take away the write permission of its folders."""
    if isinstance(error, FileNotFoundError):
        return
    if not isinstance(error, PermissionError):
        raise error
    for folder in (os.path.dirname(path), path):
        if not os.path.islink(folder) and os.path.isdir(folder):
            os.chmod(folder, 0o700)
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, onexc=force)
    else:
        os.unlink(path)
