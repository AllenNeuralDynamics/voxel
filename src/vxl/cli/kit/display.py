"""Showing things: paths, values and YAML with colors, diffs, problems, and the Next: lines. Messages go through the
toolkit (stderr); data goes through `out` (stdout)."""

import difflib
import io
import os
import sys
from collections.abc import Sequence
from enum import Enum
from pathlib import Path
from typing import Any, NamedTuple

from rich.console import Console
from rich.padding import Padding
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich_toolkit import RichToolkit
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

from .style import GRAY, grid

out = Console(highlight=False)
"""Data: lists, files and values, on stdout, so `| cat` and `> file` get them and nothing else."""
YAML_THEME = "ansi_dark"  # rich's theme made of the 16 terminal colors
_seen: set[Path] = set()  # paths shown in this run, with their folders: 1 run is 1 process


def called(path: Path | str) -> str:
    """1 rule: a path shows in full the first time in a run. After that it shows by its name, or by its path from a
    folder that showed already."""
    path = Path(path)
    if path in _seen:
        text = path.name
    else:
        folders = [folder for folder in _seen if folder in path.parents]
        text = str(path.relative_to(max(folders, key=lambda f: len(f.parts)))) if folders else short(path)
    _seen.update({path, path.parent})
    return text


def short(path: Path | str) -> str:
    text, home = str(path), str(Path.home())
    return "~" + text[len(home) :] if text.startswith(home) else text


def quote(word: str) -> str:
    return f'"{word}"' if " " in word else word


def path_text(path: Path | str, note: str = "") -> Text:
    """A path (shortened by the rule in `called`), or a template's name, as a heading line."""
    tail = f"  {note}" if note else ""
    return Text.assemble("  ", (called(path) if isinstance(path, Path) else path, "bold"), (tail, GRAY))


def dump(doc: CommentedMap) -> str:
    """A YAML document as text, its comments kept."""
    stream = io.StringIO()
    YAML().dump(doc, stream)
    return stream.getvalue()


def yaml_text(value: Any, inline: bool = False) -> str:
    """A value as YAML, the way vxl shows values: a block, or 1 line ({position: left, target: null}, true, null)."""
    stream = io.StringIO()
    yaml = YAML()
    yaml.default_flow_style, yaml.width = inline, 1_000_000 if inline else 80
    yaml.dump(plain(value), stream)
    text = stream.getvalue()
    return text.strip().removesuffix("...").strip() if inline else text


def rounded(value: Any) -> Any:
    """Floats to 6 significant digits, for people: 6.66567, not 6.665671259758542."""
    if isinstance(value, float):
        return float(f"{value:.6g}")
    return value


def plain(value: Any) -> Any:
    """A value with plain types, for showing: a model becomes its fields, an enum its name, anything else not plain its
    text; keys stay as they are (0 stays a number); floats are rounded."""
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    if isinstance(value, dict):
        return {plain(key): plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [plain(item) for item in value]
    if isinstance(value, Enum):
        return value.name
    if value is None or isinstance(value, bool | int | float | str):
        return rounded(value)
    return str(value)


def colored(text: str, language: str = "yaml") -> list[Text]:
    """Colors from the terminal's own 16 colors, so they follow the person's light or dark theme."""
    return list(Syntax("", language, theme=YAML_THEME).highlight(text).split("\n"))


def yaml(ui: RichToolkit, text: str, language: str = "yaml") -> None:
    """A file's text with colors, indented under its heading. `language`: yaml, or json for state.json."""
    for line in colored(text.rstrip("\n"), language):
        ui.print(Text.assemble("    ", line))


def page(blocks: list[tuple[Path | str, str, str]]) -> None:
    """Files as (heading, note, text). In a terminal: colors (JSON for a .json heading, else YAML), through a pager
    (like `git show`) when taller than the screen. Otherwise plain text, so `> file` gives the file."""
    if not sys.stdout.isatty():
        for heading, _, text in blocks:
            sys.stdout.write((f"# {heading}\n" if len(blocks) > 1 else "") + text)
        return

    def show() -> None:
        for heading, note, text in blocks:
            out.print(path_text(heading, note))
            for line in colored(text.rstrip("\n"), "json" if str(heading).endswith(".json") else "yaml"):
                out.print(Text.assemble("    ", line))
            out.print()

    if sum(text.count("\n") + 3 for _, _, text in blocks) <= out.size.height:
        show()
        return
    os.environ.setdefault("LESS", "FRX")  # what git sets: colors, quit when it fits, keep the screen
    with out.pager(styles=True):
        show()


def diff(ui: RichToolkit, old: str, new: str, context: int | None = None) -> None:
    """Old lines stay gray; added lines get YAML colors and a green +; removed lines a red -. `context` None: the whole
    new text; a number: only the changes, with that many lines around each."""
    old_lines, new_lines, painted = old.splitlines(), new.splitlines(), colored(new)
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    groups = [matcher.get_opcodes()] if context is None else list(matcher.get_grouped_opcodes(context))
    for number, group in enumerate(groups):
        if number:
            ui.print(Text("    …", style=GRAY))
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for j in range(j1, j2):
                    ui.print(Text("    " + new_lines[j], style=GRAY))
                continue
            for i in range(i1, i2):
                ui.print(Text.assemble(("  - ", "bold red"), (old_lines[i], "red")))
            for j in range(j1, j2):
                ui.print(Text.assemble(("  + ", "bold green"), painted[j]))


def indented(ui: RichToolkit, renderable: Table | Panel, left: int = 2) -> None:
    ui.print(Padding(renderable, (0, 0, 0, left), expand=False))


class Issue(NamedTuple):
    """1 problem in a file, shaped like the repo's: where (keys or a line), what, and its code."""

    loc: Sequence[Any]
    msg: str
    code: str | None = None


def count(number: int, word: str) -> str:
    return f"{number} {word}{'s' * (number != 1)}"


def where(issue: Any) -> str:
    return ".".join(map(str, issue.loc)) or "(file)"


def problems(ui: RichToolkit, name: Path | str, found: Sequence[Any], *, warnings: bool = False) -> None:
    """`found`: issues with loc and msg. `name`: a file (named when the line shows), or words such as "The edit".
    `warnings`: the issues do not stop the file from opening."""
    word, mark = ("warning", "warn") if warnings else ("problem", "error")
    ui.print(f"{called(name) if isinstance(name, Path) else name} has {count(len(found), word)}", mark=mark)
    rows = grid(GRAY, "")
    for issue in found:
        rows.add_row(where(issue), issue.msg)
    indented(ui, rows)


def next_lines(ui: RichToolkit, steps: dict[str, str]) -> None:
    ui.print(Text("Next:", style="bold"))
    rows = grid("", GRAY)
    for command, note in steps.items():
        rows.add_row(command, "# " + note)
    indented(ui, rows)
