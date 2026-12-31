"""F02-13 to F02-16: which tasks get the instructions of skills, and what a Worker can do with them."""

import json
from pathlib import Path
from typing import Any

from helpers import SandboxTest

from agent_dispatcher import guides
from agent_dispatcher.config import ConfigError, parse
from agent_dispatcher.worker import GO_ON

BOTH = ["benchmark-checklist", "tdd"]
INTERRUPTED = {"error": "overloaded", "error_type": "overloaded_error"}


class GuidesTest(SandboxTest):
    def use(self, setting: str) -> None:
        self.write_config(f'skills = "{setting}"\n{self.config}')

    def place(self, number: int) -> Path:
        return self.state / "input" / str(number) / guides.FOLDER

    def prompt(self, number: int) -> str:
        return (self.state / "input" / str(number) / "prompt.txt").read_text(encoding="utf-8")

    def runs(self, number: int) -> list[Any]:
        answer = json.loads(self.command("status", str(number), "--json")[1])
        return [run["skills"] for run in answer["tasks"][0]["runs"]]

    def test_f02_13_nothing_without_the_setting(self) -> None:
        self.github.add(1)
        self.work_until_ended(1)
        self.assertFalse(self.place(1).exists())
        self.assertNotIn("スキル:", self.prompt(1))
        self.assertEqual(self.runs(1), [[]])
        self.assertEqual([guides.chosen(guides.NONE, number) for number in (1, 2)], [[], []])

    def test_f02_14_a_worker_reads_them_but_cannot_change_them(self) -> None:
        self.use("all")
        self.github.add(2)
        folder = self.place(2)
        self.behaviour({
            2: {"shell": f"cat {folder}/*.md; for f in {folder}/tdd.md {folder}/new; do echo x >> $f || echo refused; done"}
        })  # fmt: skip
        self.work_until_ended(2)
        seen = self.output(2, "shell")["stdout"]
        for name in BOTH:
            original = (guides.FILES / f"{name}.md").read_text(encoding="utf-8")
            self.assertIn(original, seen)
            self.assertEqual((folder / f"{name}.md").read_text(encoding="utf-8"), original)
            self.assertIn(f"- {guides.WHEN[name]}: {folder}/{name}.md\n", self.prompt(2))
        self.assertEqual(seen.count("refused"), 2)
        self.assertTrue((folder / "LICENSE").exists())

    def test_f02_15_half_of_the_tasks(self) -> None:
        self.use("half")
        self.github.add(1)
        self.github.add(2)
        self.work_until_ended(1, 2)
        self.assertEqual([self.runs(1), self.runs(2)], [[BOTH], [[]]])
        self.assertEqual([self.place(number).exists() for number in (1, 2)], [True, False])
        self.assertNotIn("スキル:", self.prompt(2))

    def test_f02_16_a_session_that_goes_on_keeps_its_side(self) -> None:
        for number, before, after, expected in ((1, "all", "none", BOTH), (2, "none", "all", [])):
            with self.subTest(before=before, after=after):
                self.use(before)
                self.github.add(number)
                self.behaviour({number: [INTERRUPTED, {}]})
                self.once()
                self.wait_for(lambda number=number: not self.is_active(number))
                self.once()
                self.use(after)
                self.store().db.execute("UPDATE task SET wake_at = approved_at WHERE wake_at IS NOT NULL")
                self.once()
                self.assertIn(GO_ON, self.prompt(number))
                self.wait_for(lambda number=number: not self.is_active(number))
                self.once()
                self.assertEqual(self.runs(number)[:2], [expected, expected])

    def test_an_unknown_setting(self) -> None:
        with self.assertRaisesRegex(ConfigError, "skills: none、half、allのどれか"):
            parse(f'skills = "some"\n{self.config}', Path("target.toml"))
