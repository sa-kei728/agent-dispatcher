#!/usr/bin/env python3
"""Check that requirements, feature specifications, acceptance conditions, tests, source files, links, and translations agree.

Usage: python3 scripts/check_docs.py [repository root]

Exits with 0 when everything agrees, and with 1 after listing the problems.
"""

import re
import sys
from pathlib import Path

STATES = ("未着手", "作業中", "完了")
WITHDRAWN = "取り下げ"

REQ_ID = re.compile(r"REQ-\d{3}")
FEATURE_ID = re.compile(r"F\d{2}")
CONDITION_ID = re.compile(r"F\d{2}-\d+")
CONDITION_IN_TEST = re.compile(r"(?<![A-Za-z0-9])[Ff](\d{2})[-_](\d+)(?!\d)")  # F01-2, or f01_2 in a name
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
LINK_TEXT = re.compile(r"\[([^\]]*)\]\([^)]*\)")
FENCE = re.compile(r"```.*?```", re.DOTALL)
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
CODE_BLOCK = re.compile(r"^ *```[^\n]*\n(.*?)^ *```", re.DOTALL | re.MULTILINE)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
SHAPE = {
    "headings of level 2": r"^## ",
    "headings of level 3": r"^### ",
    "rows of tables": r"^\|",
    "list items": r"^ *(?:-|\d+\.) ",
}
IGNORED_DIRS = {".git", ".venv", "build", "node_modules"}


def table_rows(text):
    """Return the cells of every Markdown table row."""
    return [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in text.splitlines()
        if line.lstrip().startswith("|")
    ]


def read_requirements(root, problems):
    """Return {requirement ID: set of features, or None if withdrawn}."""
    requirements = {}
    for row in table_rows((root / "docs/requirements.md").read_text(encoding="utf-8")):
        if not REQ_ID.fullmatch(row[0]):
            continue
        req = row[0]
        if len(row) != 5:
            problems.append(f"requirements.md: {req} needs 5 columns, found {len(row)}")
            continue
        if req in requirements:
            problems.append(f"requirements.md: {req} is defined twice")
        if not row[2]:
            problems.append(f"requirements.md: {req} has no reason")
        if row[3] == WITHDRAWN:
            requirements[req] = None
            continue
        features = set(FEATURE_ID.findall(row[4]))
        if not features:
            problems.append(f"requirements.md: {req} is not covered by any feature")
        requirements[req] = features
    if not requirements:
        problems.append("requirements.md: no requirements found")
    return requirements


def read_features(root, problems):  # noqa: C901  # one check after the other for each row of a table
    """Return {feature ID: {"state": str, "reqs": set, "conditions": {ID: set of requirements}, "tests": list}}, checking each file."""
    features = {}
    for path in sorted((root / "docs/features").glob("F*.md")):
        match = FEATURE_ID.match(path.name)
        if not match:
            problems.append(f"{path.name}: the file name must start with F and two digits")
            continue
        feature = match.group()
        if feature in features:
            problems.append(f"{path.name}: {feature} is used by two files")
        rows = table_rows(path.read_text(encoding="utf-8"))
        fields = {row[0]: row[1] for row in rows if len(row) == 2}
        state = fields.get("状態", "")
        if state not in STATES:
            problems.append(f"{path.name}: 状態 must be one of {', '.join(STATES)}, found '{state}'")

        tests = re.findall(r"\btests/[\w./-]+", fields.get("テスト", ""))
        for test in tests:
            if not (root / test).is_file():
                problems.append(f"{path.name}: test file {test} does not exist")
        if state == "完了" and not tests:
            problems.append(f"{path.name}: 完了 needs at least one test file")

        condition_rows = [row for row in rows if CONDITION_ID.fullmatch(row[0])]
        conditions = [row[0] for row in condition_rows]
        for condition in conditions:
            if not condition.startswith(f"{feature}-"):
                problems.append(f"{path.name}: {condition} belongs to another feature")
        for condition in sorted({c for c in conditions if conditions.count(c) > 1}):
            problems.append(f"{path.name}: {condition} is defined twice")
        if state == "完了" and not conditions:
            problems.append(f"{path.name}: 完了 needs at least one acceptance condition")

        features[feature] = {
            "state": state,
            "reqs": set(REQ_ID.findall(fields.get("対応する要求", ""))),
            "conditions": {row[0]: set(REQ_ID.findall(row[2] if len(row) > 2 else "")) for row in condition_rows},
            "tests": [test for test in tests if (root / test).is_file()],
        }
    return features


def check_traceability(requirements, features, problems):
    for req, targets in requirements.items():
        for feature in sorted(targets or ()):
            if feature not in features:
                problems.append(f"requirements.md: {req} points to {feature}, which has no specification")
            elif req not in features[feature]["reqs"]:
                problems.append(f"{feature}: {req} is missing from 対応する要求")
    for feature, spec in features.items():
        for req in sorted(spec["reqs"]):
            if req not in requirements:
                problems.append(f"{feature}: {req} is not defined in requirements.md")
            elif requirements[req] is None:
                problems.append(f"{feature}: {req} has been withdrawn")
            elif feature not in requirements[req]:
                problems.append(f"requirements.md: {req} does not list {feature}")


def check_conditions(root, features, problems):  # noqa: C901  # one check after the other for each condition
    """Check that conditions and requirements belong together, and that the tests of finished features name each condition."""
    defined = {condition for spec in features.values() for condition in spec["conditions"]}
    for feature, spec in features.items():
        for condition, reqs in spec["conditions"].items():
            if not reqs:
                problems.append(f"{feature}: {condition} names no requirement")
            for req in sorted(reqs - spec["reqs"]):
                problems.append(f"{feature}: {condition} names {req}, which is missing from 対応する要求")
        if spec["conditions"]:
            for req in sorted(spec["reqs"].difference(*spec["conditions"].values())):
                problems.append(f"{feature}: no acceptance condition is for {req}")

        named = set()
        for test in spec["tests"]:
            found = CONDITION_IN_TEST.findall((root / test).read_text(encoding="utf-8"))
            in_test = {f"F{number}-{condition}" for number, condition in found}
            for condition in sorted(in_test - defined):
                problems.append(f"{test}: {condition} is not defined in any specification")
            named |= in_test
        if spec["state"] == "完了":
            for condition in spec["conditions"]:
                if condition not in named:
                    problems.append(f"{feature}: no test of this feature names {condition}")


def check_status(root, features, problems):
    """Check the feature table in STATUS.md against the specifications."""
    listed = {}
    for row in table_rows((root / "docs/STATUS.md").read_text(encoding="utf-8")):
        match = re.match(r"\[(F\d{2})\]", row[0])
        if match:
            listed[match.group(1)] = row[-1]
    for feature in sorted(features.keys() | listed.keys()):
        if feature not in listed:
            problems.append(f"STATUS.md: {feature} is not listed")
        elif feature not in features:
            problems.append(f"STATUS.md: {feature} has no specification")
        elif listed[feature] != features[feature]["state"]:
            problems.append(
                f"STATUS.md: {feature} is '{listed[feature]}', but its specification says "
                f"'{features[feature]['state']}'"
            )


def check_architecture(root, problems):
    """Check that the overall specification names every source file, so that its table stays complete."""
    text = (root / "docs/architecture.md").read_text(encoding="utf-8")
    for path in sorted(root.glob("agent_dispatcher/*.py")):
        if path.name not in ("__init__.py", "__main__.py") and not re.search(rf"(?<!\w){re.escape(path.name)}\b", text):
            problems.append(f"architecture.md: {path.relative_to(root).as_posix()} is not in the table of files")


def anchors(path):
    """Return the anchors that GitHub makes for the headings of a Markdown file."""
    found = set()
    for heading in re.findall(r"^#+ +(.+?) *$", FENCE.sub("", path.read_text(encoding="utf-8")), re.MULTILINE):
        slug = re.sub(r"[^\w\- ]", "", LINK_TEXT.sub(r"\1", heading).lower()).replace(" ", "-")
        name, number = slug, 0
        while name in found:
            number += 1
            name = f"{slug}-{number}"
        found.add(name)
    return found


def check_links(root, problems):
    """Check that relative links point to existing files and headings."""
    for path in sorted(root.rglob("*.md")):
        if IGNORED_DIRS & set(path.relative_to(root).parts):
            continue
        for target in LINK.findall(CODE.sub("", path.read_text(encoding="utf-8"))):
            if re.match(r"[a-z]+:", target):
                continue
            file_part, _, anchor = target.partition("#")
            file = path.parent / file_part if file_part else path
            if not file.exists():
                problems.append(f"{path.relative_to(root).as_posix()}: broken link {target}")
            elif anchor and file.suffix == ".md" and anchor.lower() not in anchors(file):
                problems.append(f"{path.relative_to(root).as_posix()}: no heading for {target}")


def shape(path: Path) -> dict[str, int]:
    """Count the parts of a document that a translation must have too."""
    text = path.read_text(encoding="utf-8")
    prose = COMMENT.sub("", CODE_BLOCK.sub("", text))
    counts = {name: len(re.findall(rule, prose, re.MULTILINE)) for name, rule in SHAPE.items()}
    lines = [line for block in CODE_BLOCK.findall(text) for line in block.splitlines()]
    # A translation may have its own comments in the code.
    counts["lines of code"] = sum(1 for line in lines if not line.strip().startswith("#"))
    return counts


def check_translations(root: Path, problems: list[str]) -> None:
    """Check that each translation has an English document with the same shape. It does not compare the meaning."""
    folder = root / "docs/ja"
    pairs = [(root / "docs" / path.relative_to(folder), path) for path in sorted(folder.rglob("*.md"))]
    if (root / "README.ja.md").exists():
        pairs.append((root / "README.md", root / "README.ja.md"))
    for english, japanese in pairs:
        name = japanese.relative_to(root).as_posix()
        if not english.exists():
            problems.append(f"{name}: the English document is missing")
            continue
        found = shape(japanese)
        for part, count in shape(english).items():
            if found[part] != count:
                problems.append(f"{name}: {found[part]} {part}, but {count} in English")


def check_sections(root: Path, problems: list[str]) -> None:
    """Check the sections of docs/rules.md that AGENTS.md names in words, and not with a link."""
    agents, rules = root / "AGENTS.md", root / "docs/rules.md"
    if not agents.exists() or not rules.exists():
        return
    headings = re.findall(r"^#+ +(?:\d+\. )?(.+?) *$", FENCE.sub("", rules.read_text(encoding="utf-8")), re.MULTILINE)
    named = re.findall(r'`docs/rules\.md` [^.]*?says (?:more )?under "([^"]+)"', agents.read_text(encoding="utf-8"))
    for name in named:
        if name not in headings:
            problems.append(f'AGENTS.md: docs/rules.md has no section "{name}"')


def check(root):
    """Return a list of problems. An empty list means everything agrees."""
    problems = []
    requirements = read_requirements(root, problems)
    features = read_features(root, problems)
    check_traceability(requirements, features, problems)
    check_conditions(root, features, problems)
    check_status(root, features, problems)
    check_architecture(root, problems)
    check_links(root, problems)
    check_translations(root, problems)
    check_sections(root, problems)
    return problems


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    problems = check(root)
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problem(s) found" if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
