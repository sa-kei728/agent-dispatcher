"""F05-1, F05-2, F05-4, F05-5 and the installation.

Windows 11 is checked by hand: all tests in WSL2 (F05-1), and VS Code and the terminals closed for 10 minutes (F05-2).
"""

import json
import os
import pty
import re
import shutil
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from fake_github import TOKEN, FakeGitHub
from helpers import CommandTest, SandboxTest

ROOT = Path(__file__).resolve().parent.parent
REAL_HOME = Path.home()
PLACES = ("zephyrproject", ".cmake", *(path.name for path in REAL_HOME.glob("zephyr-sdk-*")))


class InstallTest(CommandTest):
    def install(self):
        return subprocess.run(["sh", ROOT / "scripts/install.sh"], capture_output=True, text=True)

    def test_the_installed_copy_runs_and_not_the_sources(self):
        done = self.install()
        self.assertEqual((done.returncode, self.install().returncode), (0, 0), done.stderr)
        sources = self.home / "sources/agent_dispatcher"
        sources.mkdir(parents=True)
        (sources / "__init__.py").write_text("raise SystemExit('the sources')", encoding="utf-8")
        run = subprocess.run(
            [self.home / ".local/bin/agent-dispatcher", "status"], cwd=sources.parent, capture_output=True, text=True
        )
        self.assertEqual((run.returncode, "動いていません" in run.stdout), (0, True), run.stderr)

    @unittest.skipUnless(shutil.which("systemd-analyze"), "no systemd here")
    def test_the_service_is_valid(self):
        self.install()
        unit = self.home / ".config/systemd/user/agent-dispatcher@.service"
        text = unit.read_text(encoding="utf-8").replace("%h", str(self.home))
        (unit.parent / "agent-dispatcher@target.service").write_text(text, encoding="utf-8")
        done = subprocess.run(["systemd-analyze", "--user", "verify", unit.parent / "agent-dispatcher@target.service"],
                              capture_output=True, text=True)  # fmt: skip
        self.assertEqual((done.returncode, "agent-dispatcher" in done.stderr), (0, False), done.stderr)

    def test_both_guides_have_the_same_commands(self):
        blocks = []
        for name in ("docs/install.md", "docs/ja/install.md"):
            text = (ROOT / name).read_text(encoding="utf-8").replace("<名前>", "<name>")
            blocks.append(re.findall(r"```(?:sh|toml|powershell)\n.*?```", text, re.DOTALL))
        self.assertEqual(blocks[0], blocks[1])
        self.assertGreater(len(blocks[0]), 8)

    def test_f05_1_ci_runs_every_test_on_ubuntu_24_04(self):
        text = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"runs-on: (.*)", text), ["ubuntu-24.04"])
        self.assertRegex(
            text, r'run: python3 scripts/run_tests\.py\n +env:\n +REQUIRE_SANDBOX: "1"'
        )  # no names, and no skipping


class TerminalTest(SandboxTest):
    def test_f05_2_a_worker_outlives_the_terminal(self):
        self.behaviour({1: {"wait": True}})
        self.github.add(1)
        terminal, inside = pty.openpty()
        dispatcher = subprocess.Popen(
            ["setsid", "--ctty", sys.executable, "-m", "agent_dispatcher", "run"],
            cwd=ROOT,
            stdin=inside,
            stdout=inside,
            stderr=inside,
        )
        self.addCleanup(dispatcher.wait)
        self.addCleanup(dispatcher.kill)
        os.close(inside)
        self.wait_for(lambda: self.calls(1) == 1)
        os.close(terminal)  # what closing the window does
        self.assertEqual(dispatcher.wait(20), -signal.SIGHUP)
        self.assertTrue(self.is_active(1))
        before = len(self.command("logs", "1")[1])
        self.let_end(1)
        self.wait_for(lambda: not self.is_active(1))
        self.assertGreater(len(self.command("logs", "1")[1]), before)
        self.until(1, "レビュー待ち")
        self.assertEqual((self.calls(1), len(self.github.pulls)), (1, 1))


class OtherRepositoryTest(SandboxTest):
    def test_f05_4_another_configuration(self):
        other = FakeGitHub("someone/other")
        self.addCleanup(other.close)
        origin = self.home / "other-origin"
        subprocess.run(["git", "clone", "--quiet", self.origin, origin], check=True)
        other.origin = origin
        self.write_config(
            'repository = "someone/other"\napprovers = ["lead"]\n[limits]\nworkers = 1\n[sandbox]\nhosts = ["example.com"]\n'
            '[[verify]]\nname = "network"\ncommand = "curl -fsS -o /dev/null https://example.com && echo from-the-other"\n',
            "other",
        )
        other.add(1, ready_by="boss")
        other.add(2, ready_by="lead")
        other.add(3, ready_by="lead")
        with mock.patch.dict(os.environ, AGENT_DISPATCHER_API=other.url, AGENT_DISPATCHER_GIT=str(origin)):

            def command(*args):
                code, out, err = self.command("--config", "other", *args)
                self.assertEqual(code, 0, err)
                return out

            self.addCleanup(
                subprocess.run,
                ["systemctl", "--user", "stop", "agent-dispatcher-someone--other-*"],
                capture_output=True,
            )
            command("run", "--once")
            self.assertNotIn("#3", command("status"))  # one Worker at a time
            for _ in range(100):
                if "#2 題名2\n  レビュー待ち" in command("status"):
                    break
                command("run", "--once")
            self.assertIn("| network | 成功 |", other.pulls[0]["body"])
            self.assertIn("from-the-other", command("logs", "2"))
            self.assertIn("許可者ではない人", command("plan"))
        self.assertEqual((self.github.requests, other.pulls[0]["head"]), ([], "agent/issue-2"))


@unittest.skipUnless(
    "TARGET_REPOSITORY" in os.environ, "set TARGET_REPOSITORY to a clone of runtime-inspector-for-zephyr"
)
class ZephyrTest(SandboxTest):
    """F05-5 on a computer that has ~/zephyrproject. Takes minutes."""

    config = (
        SandboxTest.config.replace("[limits]", "[limits]\ntask_minutes = 30")
        + f"[sandbox]\nread = {json.dumps([f'{REAL_HOME}/{name}' for name in PLACES])}\n[[verify]]\nname = 'tests'\n"
        # The home folder of a test is empty. With a real configuration, the places are in "~" already.
        + f"command = 'ln -s {' '.join(f'{REAL_HOME}/{name}' for name in PLACES)} ~/; python3 -m unittest discover -v tests'\n"
    )

    def make_origin(self):
        subprocess.run(["git", "clone", "--quiet", os.environ["TARGET_REPOSITORY"], self.origin], check=True)
        subprocess.run(["git", "-C", self.origin, "checkout", "--quiet", "-B", "main"], check=True)

    def test_f05_5_the_tests_of_the_first_target(self):
        self.github.add(1)
        task = self.until(1, "レビュー待ち", "失敗", seconds=1500)
        out = self.command("logs", "1")[1]
        self.assertEqual(task["state"], "レビュー待ち", f"{task} {out[-3000:]}")
        skipped = [line for line in out.splitlines() if "... skipped" in line]
        print(re.search(r"Ran \d+ tests in .*", out)[0], *skipped, sep="\n")
        self.assertFalse(
            [line for line in skipped if re.search("zephyr|west|sdk|qemu", line.split("skipped")[1], re.IGNORECASE)]
        )
        self.assertEqual(TOKEN in out, False)


if __name__ == "__main__":
    unittest.main()
