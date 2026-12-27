"""Make a separate copy of the repository for each task."""

import base64
import os
import shutil
import subprocess

from agent_dispatcher.tasks import branch_name

TIMEOUT = 300


class WorkspaceError(Exception):
    """The copy of the repository cannot be made."""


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
        done = subprocess.run(["git", *map(str, args)], env=env, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise WorkspaceError(f"git {args[0]}が{TIMEOUT}秒で終わりません") from None
    if done.returncode:
        raise WorkspaceError(f"git {args[0]}が失敗しました: {done.stderr.strip()[-300:]}")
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

    def prepare(self, number, default_branch):
        """Return the folder of a task. An existing one keeps its work."""
        folder = self.folder(number)
        if folder.exists():
            return folder
        if not self.mirror.exists():
            git("init", "--quiet", "--bare", "--template=", self.mirror)
        branch = f"refs/heads/{default_branch}"
        git("-C", self.mirror, "fetch", "--quiet", "--no-tags", self.url, f"+{branch}:{branch}", token=self.token)
        new = self.work / f"{number}.new"  # a half-made folder never gets the final name
        shutil.rmtree(new, ignore_errors=True)
        for name in ("tmp", "cache", "claude"):
            (new / name).mkdir(parents=True)
        repo = new / "repo"
        git("clone", "--quiet", "--no-hardlinks", "--template=", "--branch", default_branch, self.mirror, repo)
        git("-C", repo, "remote", "set-url", "origin", self.public_url)
        git("-C", repo, "config", "user.name", "Agent Dispatcher")
        git("-C", repo, "config", "user.email", "agent-dispatcher@localhost")
        git("-C", repo, "switch", "--quiet", "--create", branch_name(number))
        new.rename(folder)
        return folder
