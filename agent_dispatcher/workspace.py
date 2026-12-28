"""Make a separate copy of the repository for each task."""

import base64
import os
import shlex
import shutil
import subprocess
import time

from agent_dispatcher.tasks import branch_name

TIMEOUT = 300
BUNDLE_BYTES = 500_000_000
SAFE_GIT = "git -c core.fsmonitor=false -c core.hooksPath=/dev/null"  # for a folder that belongs to a Worker, in the sandbox


class WorkspaceError(Exception):
    """Git cannot do it. A transient error can go away by itself."""

    def __init__(self, text, transient=False):
        super().__init__(text)
        self.transient = transient


class ChangesError(Exception):
    """The Worker did not leave changes that can become a pull request."""


NETWORK = ("Could not resolve", "unable to access", "Connection", "timed out", "early EOF", "RPC failed", "returned error: 5")


def fetch_news(news):
    """Return the shell command that brings the newer commits of the default branch into the folder of a task."""
    news = shlex.quote(str(news))
    return f"if [ -e {news} ]; then {SAFE_GIT} fetch --quiet {news} '+refs/heads/*:refs/remotes/origin/*' || exit 1; fi"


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
        done = subprocess.run(["git", *map(str, args)], env=env, capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise WorkspaceError(f"git {args[0]}が{TIMEOUT}秒で終わりません", True) from None
    if done.returncode:
        words = [str(word) for word in args if not str(word).startswith("-")]
        command = next((word for word in words if word in ("init", "fetch", "clone", "push", "bundle")), words[0])
        refused = "returned error: 4" in done.stderr
        transient = not refused and any(text in done.stderr for text in NETWORK)
        raise WorkspaceError(f"git {command}が失敗しました: {done.stderr.strip()[-300:]}", transient)
    return done.stdout


class Workspaces:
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

    def prepare(self, number, default_branch, branches, news):
        """Return the folder of a task. An existing one keeps its work, and news gets the newer commits for it."""
        folder, pushed = self.folder(number), f"refs/pushed/{number}"
        if not self.mirror.exists() or not self.in_mirror("for-each-ref", "--count=1"):
            self._make_mirror(default_branch)
        now = self._fetch(default_branch)
        news.unlink(missing_ok=True)
        if folder.exists():
            self._write_news(number, default_branch, news)
        else:
            self._make(folder, number, default_branch, pushed if branch_name(number) in branches else None)
            self.in_mirror("update-ref", f"refs/made/{number}", now)
        self.in_mirror("update-ref", f"refs/base/{number}", now)
        return folder

    def _make_mirror(self, default_branch):
        """Make an empty mirror. Git cannot fetch between SHA-1 and SHA-256, so it gets the format of the repository."""
        found = git("ls-remote", self.url, f"refs/heads/{default_branch}", token=self.token)
        kind = "sha256" if len(found.split("\t")[0]) == 64 else "sha1"
        shutil.rmtree(self.mirror, ignore_errors=True)
        git("init", "--quiet", "--bare", "--template=", f"--object-format={kind}", self.mirror)

    def _fetch(self, default_branch):
        """Bring the default branch of the mirror up to date, and return its commit."""
        branch = f"refs/heads/{default_branch}"
        self.in_mirror("fetch", "--quiet", "--no-tags", self.url, f"+{branch}:{branch}", token=self.token)
        return self.commit(branch)

    def _write_news(self, number, default_branch, news):
        """Write what is new on the default branch since the folder was made. Git must not run there outside the sandbox."""
        branch, made = f"refs/heads/{default_branch}", self.commit(f"refs/made/{number}")
        if made != self.commit(branch):
            self.in_mirror("bundle", "create", "--quiet", news, branch, f"^{made}")

    def _make(self, folder, number, default_branch, pushed):
        name = branch_name(number)
        if pushed:  # go on with what is on GitHub, because the branch there is never overwritten
            self.in_mirror("fetch", "--quiet", "--no-tags", self.url, f"+refs/heads/{name}:{pushed}", token=self.token)
        new = self.work / f"{number}.new"  # a half-made folder never gets the final name
        shutil.rmtree(new, ignore_errors=True)
        for part in ("tmp", "cache", "claude"):
            (new / part).mkdir(parents=True)
        repo = new / "repo"
        git("clone", "--quiet", "--no-hardlinks", "--template=", "--branch", default_branch, self.mirror, repo)
        if pushed:
            git("-C", repo, "fetch", "--quiet", "--no-tags", "origin", f"{pushed}:refs/heads/{name}")
        git("-C", repo, "remote", "set-url", "origin", self.public_url)
        git("-C", repo, "config", "user.name", "Agent Dispatcher")
        git("-C", repo, "config", "user.email", "agent-dispatcher@localhost")
        git("-C", repo, "switch", "--quiet", *([] if pushed else ["--create"]), name)
        new.rename(folder)

    def take(self, number, run_inside, has_pull):
        """Copy the commits of a Worker into the mirror, and return the last one. Raises ChangesError.

        Everything that reads the folder runs in the sandbox: the Worker could have made .git a link to another repository.
        """
        name, safe = branch_name(number), SAFE_GIT
        state = run_inside(f'cd repo && test "$({safe} symbolic-ref HEAD)" = refs/heads/{name} && {safe} status --porcelain | head -n 1000')
        if state is None:
            raise ChangesError(f"作業領域が、{name}のブランチのGitリポジトリではない")
        changed = state.decode(errors="replace").splitlines()
        if changed:
            raise ChangesError(f"コミットしていない変更が{len(changed)}件残っている: {'、'.join(line[3:] for line in changed[:5])}")
        base, taken = self.commit(f"refs/base/{number}"), f"refs/taken/{number}"
        count = run_inside(f"cd repo && {safe} rev-list --count {base}..{name}")
        if count is None or count.strip() == b"0":
            raise ChangesError("既定のブランチから分かれたコミットがない")
        content = run_inside(f"cd repo && {safe} bundle create --quiet - {name} ^{base} | head -c {BUNDLE_BYTES}")
        bundle = self.mirror.parent / f"{number}.bundle"
        try:
            bundle.write_bytes(content or b"")
            self.in_mirror("-c", "fetch.fsckObjects=true", "fetch", "--quiet", "--no-tags", bundle, f"+refs/heads/{name}:{taken}")
        except WorkspaceError as error:
            raise ChangesError(f"コミットを取り出せない: {error}") from None
        finally:
            bundle.unlink(missing_ok=True)
        commit = self.commit(taken)
        if has_pull and commit == self.commit(f"refs/pushed/{number}"):
            raise ChangesError("前のPRから、新しいコミットがない")
        return commit

    def has_old_workflows(self, number, commit, default_branch):
        """Return whether the workflows changed on the default branch, but not in this task.

        Without the permission for workflows, GitHub refuses a branch with a workflow that no other branch has in this version.
        """
        now = self._fetch(default_branch)
        differs = [self.in_mirror("diff", "--name-only", "--no-renames", between, "--", ".github/workflows")
                   for between in (f"{now}..{commit}", f"{now}...{commit}")]  # fmt: skip
        return bool(differs[0]) and not differs[1]

    def take_in(self, number, default_branch, news, run_inside):
        """Merge the default branch into the branch of a task. Safe to repeat. Raises ChangesError when Git cannot do it."""
        now = self.commit(f"refs/heads/{default_branch}")
        news.unlink(missing_ok=True)
        self._write_news(number, default_branch, news)
        merge = f"{SAFE_GIT} merge --quiet -m {shlex.quote(f'Merge {default_branch}')} {now} || {{ {SAFE_GIT} merge --abort; exit 1; }}"
        if run_inside(f"cd repo && {fetch_news(news)}\n{merge}") is None:
            raise ChangesError(f"新しい{default_branch}を取り込めない(競合など)。`retry`すると、Workerが取り込む")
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
        log = self.in_mirror("log", "--format=", "--patch", "-m", "--text", "--no-ext-diff", "--no-textconv", "--no-color",
                             "--no-renames", "--unified=0", f"refs/base/{number}..{commit}")  # fmt: skip
        place, header = "?", False
        added = []
        for line in log.split("\n"):
            if line.startswith("diff --git "):
                yield place, "\n".join(added)
                place, header, added = line.removeprefix("diff --git "), True, []
            elif header and line.startswith("+++ "):
                place, header = line[4:].removeprefix("b/"), False
                yield "ファイル名", place
            elif line.startswith("+"):
                added.append(line[1:])
        yield place, "\n".join(added)

    def push(self, number, commit, default_branch):
        """Push one commit to the branch of a task. Never overwrites, and never touches another branch."""
        name = branch_name(number)
        if name == default_branch:
            raise WorkspaceError("既定のブランチにはpushしません")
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
