"""Give a Worker the instructions of a few skills, for every task or for one half of them, so that the two can be compared.

The files in skills/ are copies from pstack-jp, commit 749a6f284472, see skills/LICENSE. A Worker cannot read the plugin
itself, because its home folder is hidden.
"""

import shutil
from pathlib import Path

FILES = Path(__file__).resolve().parent / "skills"
FOLDER = "skills"  # in the folder with the files for a Worker
NONE, HALF, ALL = CHOICES = ("none", "half", "all")
WHEN = {
    "tdd": "手軽なローカルのテストで再現できる不具合を直すとき",
    "benchmark-checklist": "測った値を報告する前",
}


def chosen(setting: str, issue: int) -> list[str]:
    """Return the skills for a task. With HALF, the number of the issue decides, so a retry never changes sides."""
    return sorted(WHEN) if setting == ALL or (setting == HALF and issue % 2) else []


def put(folder: Path, names: list[str]) -> str:
    """Replace the skills in the folder for a Worker. Return what to add to its instructions."""
    target = folder / FOLDER
    shutil.rmtree(target, ignore_errors=True)
    if not names:
        return ""
    target.mkdir(mode=0o700)
    for file in ("LICENSE", *(f"{name}.md" for name in names)):
        shutil.copyfile(FILES / file, target / file)
    lines = [f"- {WHEN[name]}: {target / name}.md" for name in names]
    head = "次の作業では、先に手順のファイルを読み、それに従ってください。同じ名前のpstackのスキルは、ほかの場所では読めません。"
    return "\n".join(["", "スキル:", head, *lines, ""])


def given(folder: Path) -> list[str]:
    """Return the skills that a Worker got."""
    return sorted(path.stem for path in (folder / FOLDER).glob("*.md"))
