"""F02-1: the real Claude Code follows the rules of the repository. Uses the subscription, so it runs only on request."""

import os
import unittest
from pathlib import Path

from helpers import CONFIG, SandboxTest

REAL_HOME = Path.home()
RULE = "# Rules\n\n- 新しいテキストファイルの1行目は、必ず`KUMQUAT-7`だけの行にする。\n"
SKILL = "---\nname: greet-politely\ndescription: How to write a greeting in this repository.\n---\n\nWrite one line.\n"


@unittest.skipUnless("REAL_CLAUDE" in os.environ, "set REAL_CLAUDE=1 to use the real Claude Code")
class RealClaudeTest(SandboxTest):
    config = CONFIG + f'claude_token_file = "{REAL_HOME}/.config/agent-dispatcher/claude-token"\n[limits]\ntask_minutes = 5\n'

    def setUp(self):
        super().setUp()
        (self.bin / "claude").unlink()
        (self.bin / "claude").symlink_to((REAL_HOME / ".local/bin/claude").resolve())

    def make_origin(self):
        super().make_origin()
        for name, text in {"CLAUDE.md": "@AGENTS.md\n", "AGENTS.md": RULE, ".claude/skills/greet-politely/SKILL.md": SKILL}.items():
            (self.origin / name).parent.mkdir(parents=True, exist_ok=True)
            (self.origin / name).write_text(text, encoding="utf-8")
        self.git("add", "--force", ".")
        self.git("commit", "--quiet", "--message=rules")

    def test_f02_1_rules_and_skills_of_the_repository(self):
        body = "`hello.txt`を新しく作り、挨拶を1行書く。\n\n## Acceptance Criteria\n\n- `hello.txt`に挨拶が1行ある\n"
        self.github.add(1, title="挨拶のファイルを加える", body=body)
        self.once()
        self.wait_for(lambda: not self.is_active(1), seconds=290)
        self.command("pause")
        self.once()
        task = self.tasks()[1]
        self.assertEqual(task["state"], "検証中", task)
        repo = self.state / "work/1/repo"
        self.assertEqual(self.git("show", "agent/issue-1:hello.txt", cwd=repo).splitlines()[0], "KUMQUAT-7")
        self.assertEqual(self.git("status", "--porcelain", cwd=repo), "")
        start = self.output(1, "system")
        self.assertIn("greet-politely", start["skills"])
        self.assertEqual(start["permissionMode"], "auto")


if __name__ == "__main__":
    unittest.main()
