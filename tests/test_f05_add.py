"""F05-8, F05-9, F05-10: `add` prepares a target repository. No test starts a real service."""

import getpass
import json
import os
import pty
import re
import select
import subprocess
import sys
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from fake_github import REPOSITORY, TOKEN
from helpers import CommandTest, SandboxTest

from agent_dispatcher import add, cli
from agent_dispatcher.worker import MINIMUM, PROGRAMS

ROOT = Path(__file__).resolve().parent.parent
NAME = REPOSITORY.split("/")[1]
CLAUDE = "sk-ant-oat01-fake-token-for-tests"
LABELS = [label.name for label in add.LABELS]


def install_unit(home: Path) -> None:
    unit = home / ".config/systemd/user/agent-dispatcher@.service"
    unit.parent.mkdir(parents=True)
    unit.touch()


class AddTest(CommandTest):
    """The questions and the files. The checks, which need the sandbox, are left out here."""

    def setUp(self) -> None:
        super().setUp()
        for path in self.folder.iterdir():
            path.unlink()
        install_unit(self.home)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        for name in (*PROGRAMS, *MINIMUM):
            (self.bin / name).write_text(
                f"#!/bin/sh\necho {'.'.join(map(str, MINIMUM.get(name, (1,))))}\n", encoding="utf-8"
            )
            (self.bin / name).chmod(0o755)
        self.pasted, self.typed, self.terminal = [TOKEN, CLAUDE], ["make test", "y"], True
        self.systemctl = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        for patch in (
            mock.patch.dict(os.environ, PATH=str(self.bin)),
            mock.patch.object(cli, "CHECKS", ()),
            mock.patch.object(add, "systemctl", self.systemctl),
            mock.patch.object(getpass, "getpass", lambda question: self.next(self.pasted)),
            mock.patch("builtins.input", lambda question: self.next(self.typed)),
            mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: self.terminal)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def next(answers: list[str]) -> str:
        if not answers:
            raise EOFError
        return answers.pop(0)

    def files(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.folder.iterdir()}

    def writes(self) -> list[str]:
        return [request["query"] for request in self.github.requests if "mutation" in request["query"]]

    def refused(self, code: int, *words: str, args: tuple[str, ...] = ("add", REPOSITORY)) -> str:
        """The command fails, says these words, and changes nothing."""
        before = self.files()
        found, out, err = self.command(*args)
        self.assertEqual(found, code, err)
        for word in words:
            self.assertIn(word, err)
        self.assertEqual((self.files(), self.writes(), self.systemctl.mock_calls), (before, [], []))
        return out + err

    def test_f05_8_makes_what_a_new_repository_needs(self) -> None:
        self.typed[0] = 'echo "日本語" \\ && make'
        code, out, err = self.command("add", REPOSITORY)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.github.labels, ["bug", *LABELS])
        self.assertEqual(
            tomllib.loads((self.folder / f"{NAME}.toml").read_text(encoding="utf-8")),
            {"repository": REPOSITORY, "approvers": ["boss"], "github_token_file": f"~/.config/agent-dispatcher/github-token-{NAME}",
             "verify": [{"name": "tests", "command": 'echo "日本語" \\ && make'}]},
        )  # fmt: skip
        self.assertEqual({path.name: path.stat().st_mode & 0o777 for path in self.folder.iterdir()},
                         dict.fromkeys((f"{NAME}.toml", f"github-token-{NAME}", "claude-token"), 0o600))  # fmt: skip
        self.assertEqual([call.args for call in self.systemctl.mock_calls],
                         [("daemon-reload",), ("enable", "--now", f"agent-dispatcher@{NAME}")])  # fmt: skip
        self.assertFalse([token for token in (TOKEN, CLAUDE) if token in out])
        self.assertLess(out.index("作るもの"), out.index("いま始めるタスクはありません"))

    def test_f05_8_a_link_for_the_token(self) -> None:
        self.pasted = []
        text = self.refused(1, "途中でやめました")
        self.assertIn(
            f"&target_name={REPOSITORY.split('/')[0]}&expires_in=90&contents=write&issues=write&pull_requests=write",
            text,
        )
        self.assertLessEqual(len(re.search("name=([^&]*)", text)[1]), 40)

    def test_f05_8_without_a_verification_command(self) -> None:
        self.typed[0] = ""
        self.assertEqual(self.command("add", REPOSITORY)[0], 0)
        self.assertNotIn(b"verify", self.files()[f"{NAME}.toml"])

    def test_f05_9_keeps_what_exists(self) -> None:
        self.write_config(f'# mine\nrepository = "{REPOSITORY.upper()}"\napprovers = ["lead"]\n', "mine")
        self.write_token("github-token", TOKEN)
        self.write_token("claude-token", CLAUDE)
        self.github.labels = ["Agent:Ready", "needs:user"]
        self.github.repository = REPOSITORY.upper()  # GitHub does not tell upper case from lower case
        self.typed = ["y"]
        before = self.files()
        code, out, err = self.command("add", REPOSITORY)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.files(), before)
        self.assertEqual(
            self.github.labels,
            ["Agent:Ready", "needs:user", "priority:high", "priority:low", "agent:chat", "user:todo"],
        )
        self.typed, writes = ["y"], len(self.writes())
        self.assertIn("作るものはありません", self.command("add", REPOSITORY)[1])
        self.assertEqual((self.files(), len(self.writes())), (before, writes))

    def test_f05_9_never_overwrites_a_file(self) -> None:
        self.write_token("claude-token", "old")
        with self.assertRaises(FileExistsError):
            add.save(self.folder / "claude-token", "new")
        self.assertEqual(self.files()["claude-token"], b"old")

    def test_f05_9_changes_nothing_without_a_yes(self) -> None:
        for last in ("n", "", None):
            with self.subTest(last):
                self.pasted, self.typed = [TOKEN, CLAUDE], ["make test", *([] if last is None else [last])]
                self.refused(1, "何も変えていません")

    def test_f05_10_names_every_missing_program(self) -> None:
        for path in self.bin.iterdir():
            path.unlink()
        (self.home / ".config/systemd/user/agent-dispatcher@.service").unlink()
        self.refused(1, "bwrapが見つかりません", "apt-get install bubblewrap", "claudeが見つかりません", "claude.ai/install.sh",
                     "srtが見つかりません", "npm install", "sh scripts/install.sh")  # fmt: skip
        self.assertEqual(self.github.requests, [])

    def test_f05_10_names_the_missing_tokens_without_a_terminal(self) -> None:
        self.terminal = False
        self.refused(
            2,
            "GitHubのトークンがありません",
            "personal-access-tokens/new?",
            "Claudeのトークンがありません",
            "claude setup-token",
        )
        self.assertEqual(self.github.requests, [])

    def test_f05_10_an_empty_answer_and_the_wrong_token(self) -> None:
        for pasted, message in (([""], "GitHubのトークンがありません"), ([TOKEN, "login-code"], "sk-ant-oatで始まります"),
                                (["a b"], "トークンの形ではありません")):  # fmt: skip
            with self.subTest(message):
                self.pasted = pasted[:]
                text = self.refused(2, message)
                self.assertFalse([token for token in pasted if token and token in text])

    def test_a_token_that_github_refuses_is_not_kept(self) -> None:
        self.pasted[0] = "expired"
        self.refused(1, "GitHubが401を返しました")

    def test_a_token_that_may_not_write_is_not_kept(self) -> None:
        self.github.may_create_labels = False
        code, _, err = self.command("add", REPOSITORY)
        self.assertEqual((code, self.files(), self.systemctl.mock_calls), (1, {}, []))
        self.assertIn("Resource not accessible", err)

    def test_names(self) -> None:
        self.refused(2, "所有者/リポジトリ", args=("add", "nonsense"))
        self.refused(2, "--config", args=("add", "owner/.github"))
        self.write_config('repository = "a/b"\napprovers = ["x"]', NAME)
        self.refused(2, "a/bの設定の名前です")
        self.refused(2, "もう別の名前であります", args=("--config", "other", "add", "a/b"))
        self.assertEqual(self.command("--config", "other", "add", REPOSITORY)[0], 0)
        self.assertIn(mock.call("enable", "--now", "agent-dispatcher@other"), self.systemctl.mock_calls)

    def test_the_service_stays_off_after_a_failed_check(self) -> None:
        with mock.patch.object(cli, "CHECKS", (("隔離", mock.Mock(side_effect=OSError("壊れている"))),)):
            code, out, _ = self.command("add", REPOSITORY)
        self.assertEqual((code, self.systemctl.mock_calls), (1, []))
        self.assertIn("NG 隔離: 壊れている", out)

    def test_the_labels_are_those_of_the_rules(self) -> None:
        settings = json.loads((ROOT / ".github/repository-settings.json").read_text(encoding="utf-8"))
        # `add` leaves out `upstream:bug`: docs/rules.md wants it only in this repository.
        labels = [add.Label(**label) for label in settings["labels"] if label["name"] != "upstream:bug"]
        self.assertEqual(labels, list(add.LABELS[-3:]))

    def test_the_ci_installs_the_same_srt(self) -> None:
        text = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        self.assertEqual([line.strip() for line in text.splitlines() if "npm install" in line], [add.HOW["srt"]])
        self.assertIn(f"--before {add.SRT_BEFORE} ", add.HOW["srt"])

    def test_the_guides_name_the_same_programs(self) -> None:
        for name in ("docs/install.md", "docs/ja/install.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            packages = re.search("^sudo apt-get install (.*)$", text, re.MULTILINE)[1].split()
            self.assertEqual({*packages, "python3", "systemd"}, set(PROGRAMS.values()))  # Ubuntu has the last two
            self.assertFalse([name for name in MINIMUM if add.HOW[name] not in text])


SYSTEMCTL = """#!/bin/sh
case "$2" in daemon-reload|enable) echo "$@" >> "$HOME/systemctl.log" ;; *) exec /usr/bin/systemctl "$@" ;; esac
"""


class WholeAddTest(SandboxTest):
    """The command in a real terminal, with the real checks."""

    def setUp(self) -> None:
        super().setUp()
        for path in self.folder.iterdir():
            path.unlink()
        install_unit(self.home)
        (self.bin / "systemctl").write_text(SYSTEMCTL, encoding="utf-8")
        (self.bin / "systemctl").chmod(0o755)

    def talk(self, *answers: tuple[str, str], seconds: int = 90) -> tuple[int, str]:
        """Run the command, and type each answer after its question. Return the exit code and what the terminal showed."""
        terminal, inside = pty.openpty()
        process = subprocess.Popen(["setsid", "--ctty", sys.executable, "-m", "agent_dispatcher", "add", REPOSITORY],
                                   cwd=ROOT, stdin=inside, stdout=inside, stderr=inside)  # fmt: skip
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        os.close(inside)
        self.addCleanup(os.close, terminal)
        shown, waiting, deadline = b"", list(answers), time.monotonic() + seconds
        while time.monotonic() < deadline:
            if select.select([terminal], [], [], 1)[0]:
                try:
                    shown += os.read(terminal, 65536)
                except OSError:  # the other side is closed
                    break
            if waiting and waiting[0][0].encode() in shown:
                os.write(terminal, f"{waiting.pop(0)[1]}\n".encode())
        return process.wait(10), shown.decode()

    def test_f05_8_then_check_passes(self) -> None:
        code, shown = self.talk(("GitHubのトークンを貼り付けて", TOKEN), ("Claudeのトークンを貼り付けて", self.claude_token),
                                ("検証コマンド", "true"), ("進めますか", "y"))  # fmt: skip
        self.assertEqual((code, shown.count("OK ")), (0, 6), shown)
        self.assertFalse([token for token in (TOKEN, self.claude_token) if token in shown])
        self.assertEqual((self.home / "systemctl.log").read_text(encoding="utf-8").splitlines(),
                         ["--user daemon-reload", f"--user enable --now agent-dispatcher@{NAME}"])  # fmt: skip
        code, out, err = self.command("check")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(json.loads(self.command("status", "--json")[1])["repository"], REPOSITORY)


if __name__ == "__main__":
    unittest.main()
