"""The documents in docs/interfaces/ and their translations name what the code really has: names, values, states, and files."""

import json
import re
import shutil
import tomllib
from collections.abc import Iterator
from dataclasses import MISSING, Field, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from helpers import CONFIG, CommandTest, SandboxTest

from agent_dispatcher import cli, guides
from agent_dispatcher import config as configuration
from agent_dispatcher.github import API, MARK
from agent_dispatcher.publish import BEGIN, BODY, END, FOLLOW_UPS, comment_body, pull_section
from agent_dispatcher.shared import FORMAT
from agent_dispatcher.store import NOTICED, SCHEMA_VERSION, Kind, Record, State
from agent_dispatcher.tasks import CHAT, PRIORITIES, READY, branch_name
from agent_dispatcher.worker import NEWS, REPORT_SCHEMA, TOKEN, Workers

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = {"en": ROOT / "docs/interfaces", "ja": ROOT / "docs/ja/interfaces"}
PLACEHOLDERS = {
    "番号": "number", "名前": "name", "所有者": "owner", "リポジトリ": "repository", "実行": "run", "順番": "place", "ID": "id",
    "時刻": "time", "状態": "state", "理由の区分": "kind of reason", "理由": "reason", "開発者が次にできること": "what the developer can do next",
}  # fmt: skip
Row = list[str]


def read(language: str, document: str) -> str:
    """Return a document with the English placeholders, such as <number>, in both languages."""
    text = (FOLDERS[language] / f"{document}.md").read_text(encoding="utf-8")
    return re.sub(
        r"([<\[])([^<>\[\]`]+)([>\]])", lambda found: found[1] + PLACEHOLDERS.get(found[2], found[2]) + found[3], text
    )


def sections(text: str) -> list[tuple[str, str]]:
    """Return (heading, text up to the next heading of any level)."""
    parts = re.split(
        r"^#+ (.+)$", re.sub(r"^```sh$.*?^```$", "", text, flags=re.MULTILINE | re.DOTALL), flags=re.MULTILINE
    )
    return list(zip(parts[1::2], parts[2::2], strict=True))


def section(document: str, heading: str) -> list[tuple[str, str]]:
    """Return (language, text) of a section. Both languages have the same sections in the same order, see check_docs.py."""
    place = [name for name, _ in sections(read("en", document))].index(heading)
    return [(language, sections(read(language, document))[place][1]) for language in FOLDERS]


def tables(text: str) -> list[list[Row]]:
    """Return the rows of each table, without its head."""
    found = re.findall(r"(?:^\|.*\n)+", text, re.MULTILINE)
    return [[line.strip("| ").split(" | ") for line in table.splitlines()[2:]] for table in found]


def rows(document: str, heading: str, table: int = 0) -> list[tuple[str, dict[str, Row]]]:
    """Return (language, {code in the first cell: the other cells}) of a table."""
    return [
        (language, {row[0].strip("`"): row[1:] for row in tables(text)[table]})
        for language, text in section(document, heading)
    ]


def code(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def values(answer: Any, name: str = "") -> Iterator[tuple[str, Any]]:
    """Return the name, as the documents write it, and the value of each field of a JSON object."""
    if isinstance(answer, dict):
        for key, value in answer.items():
            place = f"{name}.{key}" if name else key
            yield place, value
            yield from values(value, place)
    if isinstance(answer, list):
        for item in answer:
            yield from values(item, f"{name}[]")


def report_fields(schema: dict[str, Any], name: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Return the name and the schema of each field of the report."""
    for option in schema.get("anyOf", [schema]):
        for key, value in option.get("properties", {}).items():
            place = f"{name}.{key}" if name else key
            yield place, value
            yield from report_fields(value, place)
    if "items" in schema:
        yield from report_fields(schema["items"], f"{name}[]")


class InterfacesTest(CommandTest):
    def test_the_same_documents_in_both_languages(self) -> None:
        names = [{path.name for path in folder.glob("*.md")} for folder in FOLDERS.values()]
        self.assertEqual(names[0], names[1])
        for index in ("docs/rules.md", "docs/ja/rules.md"):
            text = (ROOT / index).read_text(encoding="utf-8")
            self.assertEqual({name for name in names[0] if f"(interfaces/{name}" not in text}, set(), index)

    # cli.md

    def test_commands(self) -> None:
        choices = next(action.choices for action in cli.parser()._actions if isinstance(action.choices, dict))
        known = {}
        for name, command in choices.items():
            words = (
                command.format_usage().replace("[number]", "[NUMBER]").replace(" number", " <number>").lower().split()
            )
            known[name] = set(words[words.index(name) :]) - {"[-h]"}
        for language, found in rows("cli", "Commands"):
            with self.subTest(language):
                self.assertEqual({cell.split()[0]: set(cell.split()) for cell in found}, known)

    def test_exit_codes(self) -> None:
        with self.assertRaises(SystemExit) as wrong:
            self.command("nonsense")
        calls = (("status",), ("status", "999"), ("--config", "nope", "status"))
        ended = {str(self.command(*words)[0]) for words in calls} | {str(wrong.exception.code)}
        self.assertEqual([self.command(*words)[0] for words in calls], [0, 1, 2])
        for language, found in rows("cli", "Exit codes and output"):
            with self.subTest(language):
                self.assertEqual(set(found), ended)

    def test_the_fields_of_plan(self) -> None:
        self.write_config(CONFIG + "[limits]\nworkers = 1\n")
        for number in (1, 2):
            self.github.add(number)
        self.github.add(3, body="")
        answer = json.loads(self.command("plan", "--json")[1])
        self.assertTrue(answer["start"] and answer["waiting"] and answer["refused"] and answer["hold"])
        for language, found in rows("cli", "`plan --json`"):
            with self.subTest(language):
                self.assertEqual(set(found), {name for name, _ in values(answer)})

    def test_states_and_reasons(self) -> None:
        for language, found in rows("cli", "States and reasons"):
            with self.subTest(language):
                self.assertEqual(list(found), [state.value for state in State])
        for language, found in rows("cli", "States and reasons", table=1):
            with self.subTest(language):
                self.assertEqual(
                    {label: code(row[0]) for label, row in found.items()},
                    {kind.label: [kind.state.value] for kind in Kind},
                )

    def test_environment_variables(self) -> None:
        sources = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "agent_dispatcher").glob("*.py"))
        for language, found in rows("cli", "Environment variables"):
            with self.subTest(language):
                self.assertEqual(set(found), set(re.findall(r"AGENT_DISPATCHER_\w+", sources)))
                self.assertEqual(code(found["AGENT_DISPATCHER_API"][0]), [API])
                address = code(found["AGENT_DISPATCHER_GIT"][0])[0].replace(
                    "<owner>/<repository>", "{config.repository}"
                )
                self.assertIn(f'"AGENT_DISPATCHER_GIT", f"{address}"', sources)

    # configuration.md

    def check_default(self, item: Field[Any], written: str) -> None:
        if item.default_factory is configuration.pc_memory:
            self.assertIn(written, ("Memory of the PC, rounded down", "PCのメモリの量(1 GiB未満は切り捨て)"))
            return
        default = item.default if item.default_factory is MISSING else item.default_factory()
        if default is MISSING or default is None:
            self.assertIn(written, ("required", "必須") if default is MISSING else ("none", "なし"), item.name)
        else:
            value = tomllib.loads(f"value = {written.strip('`')}")["value"]
            self.assertEqual(item.metadata["check"](value), default, item.name)

    def test_the_keys_and_their_defaults(self) -> None:
        groups = (
            ("General", "", configuration.Config), ("Limits", "limits.", configuration.Limits),
            ("Sandbox", "sandbox.", configuration.Sandbox), ("Verification commands", "verify[].", configuration.Verify),
            ("The common file", "", configuration.Common),
        )  # fmt: skip
        for heading, start, cls in groups:
            known = {start + item.name: item for item in fields(cls) if "check" in item.metadata}
            for language, found in rows("configuration", heading):
                with self.subTest(heading, language=language):
                    self.assertEqual(list(found), list(known))
                    for name, item in known.items():
                        self.check_default(item, found[name][1])

    def test_the_ranges_of_the_limits(self) -> None:
        checks = {f"limits.{item.name}": item.metadata["check"] for item in fields(configuration.Limits)}
        checks |= {item.name: item.metadata["check"] for item in fields(configuration.Common)}
        for language, found in [*rows("configuration", "Limits"), *rows("configuration", "The common file")]:
            for name, row in found.items():
                with self.subTest(name, language=language):
                    low, high = map(int, re.findall(r"\d+", row[0]))
                    self.assertEqual([checks[name](value) for value in (low, high)], [low, high])
                    for value in (low - 1, high + 1):
                        self.assertRaises(ValueError, checks[name], value)

    def test_the_places_that_a_worker_never_gets(self) -> None:
        for language, text in section("configuration", "Sandbox"):
            with self.subTest(language):
                self.assertEqual(
                    {name for name in code(text) if name.startswith("~/")},
                    {str(path) for path in configuration.PRIVATE},
                )

    def test_the_example_can_be_used(self) -> None:
        for language, text in section("configuration", "File"):
            with self.subTest(language):
                self.write_config(re.findall(r"```toml\n(.*?)```", text, re.DOTALL)[0])
                self.assertEqual(self.command("status")[0], 0)

    # service.md

    def test_the_service(self) -> None:
        unit = re.findall(
            r"<<'UNIT'\n(.*?)^UNIT$",
            (ROOT / "scripts/install.sh").read_text(encoding="utf-8"),
            re.DOTALL | re.MULTILINE,
        )[0]
        known = dict(
            line.split("=", 1)
            for line in unit.replace("%h", "~").replace("%i", "<name>").splitlines()
            if re.match(r"\w+=", line)
        )
        del known["Description"]
        for language, found in rows("service", "Service"):
            with self.subTest(language):
                self.assertEqual({name: row[0].strip("`") for name, row in found.items()}, known)

    def test_the_name_of_a_unit_and_the_format_of_the_state(self) -> None:
        unit = Workers(configuration.Config("<owner>/<repository>", ())).unit("<number>")
        for language in FOLDERS:
            with self.subTest(language):
                self.assertIn(f"`{unit}`", read(language, "service"))
                for file, version in (("state", SCHEMA_VERSION), ("shared", FORMAT)):
                    self.assertEqual(
                        re.findall(rf"`{file}\.db`(?: has the format |の形式は)(\d+)", read(language, "service")),
                        [str(version)],
                    )

    # worker.md

    def test_the_report(self) -> None:
        known = dict(report_fields(REPORT_SCHEMA))
        for language, found in rows("worker", "Report"):
            with self.subTest(language):
                self.assertEqual(list(found), list(known))
                for name, schema in known.items():
                    self.assertEqual("`null`" in found[name][0], "anyOf" in schema, name)
                    if "enum" in schema:
                        self.assertEqual(code(found[name][1]), schema["enum"], name)

    # github.md

    def test_labels_and_branches(self) -> None:
        for language, found in rows("github", "Labels"):
            with self.subTest(language):
                self.assertEqual(list(found), [READY, *filter(None, PRIORITIES), CHAT])
        for document in ("github", "worker"):
            for language in FOLDERS:
                self.assertIn(f"`{branch_name('<number>')}`", read(language, document), (document, language))

    def test_the_section_of_a_pull_request(self) -> None:
        extra = {"type": "Task", "title": "t", "body": "b"}
        report = {"unverified": ["u"], "follow_ups": [extra] * (FOLLOW_UPS + 1)}
        written = pull_section(report, [{"name": "n", "result": "成功", "detail": "", "first": "f"}], ["r.md"])
        inner = written.removeprefix(BEGIN).removesuffix(END).strip().split("\n\n")
        parts = [part for part in inner if not part.startswith(("| ", "- "))]
        for language, text in section("github", "Pull request"):
            with self.subTest(language):
                names = [row[0].strip("`") for row in tables(text)[0]]
                self.assertEqual([name in part for name, part in zip(names, parts, strict=True)], [True] * len(names))
                self.assertTrue(f"`{BEGIN}`" in text and f"`{END}`" in text and f"{BODY:,}" in text)

    def test_the_comment(self) -> None:
        record = Record(1, "t", datetime.now(UTC), None, State.FAILED, Kind.TIME, "<reason>", None, 0, "<time>")
        written = f"{MARK} {record.notice} -->\n{comment_body(record, self.home)}"
        for real, name in (
            (State.FAILED.value, "state"),
            (Kind.TIME.label, "kind of reason"),
            (Kind.TIME.next_step, "what the developer can do next"),
        ):
            written = written.replace(real, f"<{name}>")
        for language, text in section("github", "Comments"):
            with self.subTest(language):
                before, example = re.findall(r"^(.*?)```text\n(.*?)\n```", text, re.DOTALL)[0]
                self.assertEqual((example, set(code(before))), (written, {state.value for state in NOTICED}))

    def test_how_many_issues_a_run_makes(self) -> None:
        for language, text in section("github", "Issues from a Worker"):
            with self.subTest(language):
                self.assertEqual(
                    ["".join(found) for found in re.findall(r"up to (\d+)|(\d+)件まで", text)], [str(FOLLOW_UPS)]
                )


class RealRunTest(SandboxTest):
    """One real run for all of these, because it takes seconds."""

    config = (
        "skills = 'all'\n"
        + SandboxTest.config
        + "[[verify]]\nname = 'tests'\ncommand = 'test -e $TMPDIR/again || { touch $TMPDIR/again; exit 1; }'\n"
    )

    def test_status_files_and_environment(self) -> None:
        reset = int(datetime.now(UTC).timestamp()) + 3600
        windows = {name: {"utilization": 0.1, "resetsAt": reset} for name in ("five_hour", "seven_day")}
        refused = {"error": "limit reached", "error_type": "rate_limit_error", "rejected": {"resetsAt": reset}}
        self.behaviour({1: {"usage": windows}, 2: refused})
        self.github.add(1)
        self.assertEqual(self.until(1, "レビュー待ち", "失敗")["state"], "レビュー待ち")
        self.github.add(2)
        self.assertEqual(self.until(2, "利用制限待ち", "失敗")["state"], "利用制限待ち")
        self.check_status(json.loads(self.command("status", "--json")[1]))
        self.check_places()
        self.check_logs(self.state / "logs/1/1")
        self.check_input(self.state / "input/1")
        self.check_environment()

    def check_status(self, answer: dict[str, Any]) -> None:
        fields = [
            (re.sub(r"^usage\.[^.]+", "usage.<name>", name), value)
            for name, value in values(answer)
            if ".report." not in name
        ]
        found = [(name, value) for name, value in fields if name != "usage.<name>"]
        for language, documented in rows("cli", "`status --json`"):
            with self.subTest("status", language=language):
                self.assertEqual({name for name, _ in found}, set(documented))
                self.assertEqual(
                    {name for name, value in found if value is None and "`null`" not in documented[name][0]}, set()
                )
                self.assertEqual(set(answer["usage"]), set(code(documented["usage"][1])))

    def check_places(self) -> None:
        base = self.state.parent
        real = {f"<owner>--<repository>/{path.name}" for path in self.state.iterdir()} | {
            path.name for path in base.iterdir() if path != self.state
        }
        real = {name for name in real if not name.endswith(("-wal", "-shm"))}  # SQLite makes them next to state.db
        for language, documented in rows("service", "Files of the Dispatcher"):
            with self.subTest("places", language=language):
                self.assertEqual({re.sub(r"/<(number|id)>.*", "", name) for name in documented}, real)

    def check_logs(self, folder: Path) -> None:
        real = {
            re.sub(r"^verify-1-[0-9a-f]{8}(-again)?$", "verify-<place>-<id>", path.name) for path in folder.iterdir()
        }
        again = [path.name for path in folder.glob("verify-*-again")]
        for language, documented in rows("service", "Logs"):
            with self.subTest("logs", language=language):
                self.assertEqual((set(documented), len(again)), (real, 1))

    def check_input(self, folder: Path) -> None:
        real = {path.name for path in folder.iterdir() if path.suffix in (".md", ".txt")}
        skills = {f"{guides.FOLDER}/{path.name}" for path in (folder / guides.FOLDER).glob("*.md")}
        for language, documented in rows("worker", "Files"):
            with self.subTest("input", language=language):
                self.assertEqual(set(documented), real | {NEWS, f"{guides.FOLDER}/"})
        for language, documented in rows("worker", "Skills"):
            with self.subTest("skills", language=language):
                self.assertEqual(set(documented), skills)

    def check_environment(self) -> None:
        loaded = configuration.load(self.folder / "target.toml")
        work = self.home / "work"
        for with_token in (True, False):
            command = Workers(loaded).command(7, work, "true", with_token)
            script = Path(command[-1]).read_text(encoding="utf-8")
            outside = dict(word.split("=", 1) for word in command[2:] if re.match(r"[A-Z_]+=", word))
            real = {*outside, *re.findall(r"^export (\w+)=", script, re.MULTILINE)}
            for language, documented in rows("worker", "Environment"):
                with self.subTest("environment", language=language, with_token=with_token):
                    self.assertEqual(set(documented) - (set() if with_token else {TOKEN}), real)
                    self.assertEqual(code(documented["LANG"][0]), [outside["LANG"]])
        shutil.rmtree(self.state / "input/7")
