"""A home folder with a configuration, and the command line running in it."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fake_github import REPOSITORY, TOKEN, FakeGitHub  # noqa: E402

from agent_dispatcher import cli  # noqa: E402

CONFIG = f"""
repository = "{REPOSITORY}"
approvers = ["boss"]
"""


class CommandTest(unittest.TestCase):
    config = CONFIG

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.github = FakeGitHub()
        self.addCleanup(self.github.close)
        patch = mock.patch.dict(os.environ, HOME=str(self.home), AGENT_DISPATCHER_API=self.github.url)
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = self.home / ".config/agent-dispatcher"
        self.folder.mkdir(parents=True, mode=0o700)
        self.write_config(self.config)
        self.write_token("github-token", TOKEN)

    def write_config(self, text, name="target"):
        (self.folder / f"{name}.toml").write_text(text, encoding="utf-8")

    def write_token(self, name, token, mode=0o600):
        (self.folder / name).write_text(token, encoding="utf-8")
        (self.folder / name).chmod(mode)

    def command(self, *args):
        """Return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def plan(self):
        """Return (numbers that start, {number: reason})."""
        code, out, err = self.command("plan", "--json")
        self.assertEqual((code, err), (0, ""))
        answer = json.loads(out)
        return [issue["number"] for issue in answer["start"]], {i["number"]: i["reason"] for i in answer["refused"]}
