"""Voxel's command line: the look of every command, questions and flags, showing files and values, and the edit
loop. `vxl` and the drivers' tools are built on it. It needs the `cli` extra: ``vxlib[cli]``.

It knows nothing about Voxel's files or instruments: the programs built on it do. It sits on Typer and rich-toolkit
and adds what a CLI needs and they do not give.

The style of every vxl command, and the toolkit that uses it.

`Style` is a rich-toolkit style: the program's mark at the start of a command that asks (rich-toolkit's
`render_context_enter`), message lines with a mark, and the Vite+ look for questions. A question shows a blue angle
mark while it is open and a gray ◇ with the answer when done; a note goes right under it. Options show ● under the
cursor and ○ on the rest; a description shows only under the cursor. Boxes show ■ when checked and □ when not.
Errors get a yellow ▲, Ctrl+C a red ■. A wait shows a blue spinner in place of the mark, and a long one a bar under
it. `Group` and `Command` print --help in the same style, the way Click formats help: by overriding `format_help`.

`App` is a program: a Typer app with those --help pages, -h, and a title and a version for the mark. `App.run()` ends
every error and Ctrl+C the vxl way, and `Version` adds --version. A driver's tool is 1 `App` of 1 command, with
`app.run` as its script.

Messages, questions and the mark go to stderr; data (lists, files, values, JSON) goes to stdout, as clig.dev asks.

Showing things: paths, values and YAML with colors, diffs, problems, and the Next: lines. Messages go through the
toolkit (stderr); data goes through `out` (stdout).

Answer types.

Each answer type is a Pydantic type: a typed answer and a flag go through the same TypeAdapter, and rich-toolkit's
`Input` takes it as its validator. A check raises ValueError that says what to give. `fresh` makes a check that needs
other answers: a name not in use.

Asking, on top of rich-toolkit: what the toolkit does not do for a CLI.

`Question` writes a question once: the same line gives its prompt, its flag (or argument), its --help line, its answer
type, and the key of its answer and its default. `Form` is 1 run of a command's questions: a flag answers its question,
else the person answers, with the defaults in the box. With no person to ask (--no-input, no terminal, CI), a question
takes its default, or the command stops and names the flag to give. Menus and confirms only run with a person.

`CommandError` ends a command from anywhere: what is wrong and a hint; `App.run()` prints it the vxl way.

Editing files in the person's editor, the way `git commit` does: check, show the changes, ask, save."""

import difflib
import io
import os
import re
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable, Collection, Generator, Sequence
from dataclasses import dataclass
from enum import Enum
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple, NoReturn, override
from unittest.mock import patch

import rich.console
import rich_toolkit.styles.base as toolkit_style
import typer
import typer.core
from pydantic import AfterValidator, TypeAdapter, ValidationError
from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderableType
from rich.padding import Padding
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich_toolkit import RichToolkit
from rich_toolkit.element import CursorOffset, Element
from rich_toolkit.input import Input
from rich_toolkit.menu import Menu, Option
from rich_toolkit.progress import Progress
from rich_toolkit.styles.base import BaseStyle
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from typer.models import CommandFunctionType

from vxlib.issues import describe_chain, error_chain
from vxlib.schema import error_message

# === The style ===


GRAY = "bright_black"
BLUE = "bright_blue"
SPINNER = ("◒◐◓◑", "-\\|/")  # clack's frames; without Unicode, the old ASCII spinner
MARKS = {  # message kind: (mark, mark without Unicode, color)
    "done": ("◆", "*", "green"),
    "info": ("●", "-", BLUE),
    "warn": ("▲", "!", "yellow"),
    "error": ("■", "x", "red"),
}


NAME = "Voxel"
"""The program's name in the mark, before the title and the version."""
LOGO = (("▀", "#22CC75"), ("▄", "#CCB222"), ("▀", "#CC2250"))  # web/kit VoxelLogo: green, yellow below, red
"""The blocks of the mark before the name, each a character and its color."""
DOCS = "https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/index.md"
"""The link at the end of every --help."""


@dataclass
class Mark:
    title: str | None = None
    """The word after the program's name when the toolkit is given no title: the program's title, or the command the
    person ran (Setup, Instrument, …). `App` sets it."""
    version: str = ""
    """The program's version, last in the mark and given by --version. `App` sets it from its package."""


MARK = Mark()


def toolkit(logo: bool = False, json: bool = False, title: str | None = None) -> RichToolkit:
    """The toolkit every command asks and prints through. `logo`: the command asks a person, so the mark comes
    first, with `title` after the program's name, or ``MARK.title`` when there is none. `json`: --json; messages and
    the mark are left out and `ui.output(data)` writes JSON. Ctrl+C reaches `App.run`, which says "Cancelled."."""
    return RichToolkit(style=Style(logo, title), handle_keyboard_interrupts=False, mode="json" if json else "human")


def _default_color(default_color: str = "") -> str:
    """The color rich-toolkit gives when the terminal does not answer, without asking the terminal."""
    return default_color


class Style(BaseStyle):
    base_theme = {  # noqa: RUF012 (BaseStyle declares it as a plain class attribute)
        **BaseStyle.base_theme,
        "text": "default",
        "active": BLUE,
        "selected": f"bold {BLUE}",
        "result": GRAY,
        "error": "yellow",
        "cancelled": "red",
        "placeholder": GRAY,
    }

    def __init__(self, logo: bool = False, title: str | None = None) -> None:
        # rich-toolkit asks the terminal for its background and text colors, and waits 1 s for each answer that does
        # not come. It uses them only to fade log lines under a progress, which vxl does not show: its defaults do.
        with patch.multiple(
            toolkit_style, get_terminal_background_color=_default_color, get_terminal_text_color=_default_color
        ):
            super().__init__()
        self.console.stderr = True  # messages and questions; data goes to stdout
        self.logo, self.title = logo, title

    def render_context_enter(self) -> RenderableType | None:
        """The mark and the title in gray, after a blank line, with a blank line under it. Without a title,
        ``MARK.title``."""
        if not self.logo:
            return None
        title = self.title if self.title is not None else (MARK.title or "")
        return rich.console.Group(Text(""), self.brand(title), Text(""))

    def render_context_exit(self) -> RenderableType | None:
        return None

    def empty_line(self) -> RenderableType:
        return ""

    def render_element(
        self, element: Any, is_active: bool = False, done: bool = False, parent: Element | None = None, **metadata: Any
    ) -> RenderableType:
        """`ui.print_title(NAME)` shows the mark after a blank line (the root --help).
        `ui.print(message, mark="done")` shows a message line; `cause=` adds the chain of the error behind it, and
        `detail=` a hint, each as a gray line under it."""
        if metadata.get("title"):
            return rich.console.Group(Text(""), self.brand())
        if kind := metadata.get("mark"):
            symbol, fallback, color = MARKS[kind]
            line = Text.assemble((self.symbol(symbol, fallback=fallback) + " ", color), element)
            if kind == "error":
                line.stylize("red", 2)
            under: list[Text] = []
            if cause := metadata.get("cause"):
                under.append(Text(f"  Cause: {describe_chain(cause)}", style=GRAY))
            if detail := metadata.get("detail"):
                under.append(Text.assemble("  ", hint(detail), style=GRAY))
            return rich.console.Group(line, *under) if under else line
        return super().render_element(element, is_active, done, parent, **metadata)

    def brand(self, word: str = "") -> Text:
        """The :data:`LOGO` blocks in 1 line, then :data:`NAME`, then `word` and the program's version in the
        terminal's gray (it follows a light or dark theme). Without Unicode, only the words."""
        blocks = [(self.symbol(block, fallback=""), color) for block, color in LOGO]
        name = Text.assemble(*blocks, "  " if blocks and blocks[0][0] else "", (NAME, "bold"))
        words = " ".join(part for part in (word, MARK.version) if part)
        return name.append(f" {words}", style=GRAY) if words else name

    # Questions

    def get_cursor_offset_for_element(self, element: Element, parent: Element | None = None) -> CursorOffset:
        offset = super().get_cursor_offset_for_element(element, parent)
        if isinstance(element, Menu) and element.allow_filtering:  # typed text sits after the question, on its line
            label = element.label if isinstance(element.label, Text) else Text.from_markup(element.label or "")
            typed = offset.left - len(element.filter_prompt)
            return CursorOffset(top=offset.top - 1, left=2 + label.cell_len + 1 + typed)
        if isinstance(element, Input) and not element.inline:
            return CursorOffset(top=offset.top + (1 if element.metadata.get("note") else 0), left=offset.left + 2)
        return offset

    def _title(self, element: Input | Menu[Any], done: bool) -> list[Text]:
        if getattr(element, "cancelled", False):  # Field and Picker say so; rich-toolkit keeps it private
            marker = (self.symbol("■", fallback="x") + " ", "red")
        elif element.valid is False:
            marker = (self.symbol("▲", fallback="!") + " ", "yellow")
        elif done:
            marker = (self.symbol("◇", fallback="o") + " ", GRAY)
        else:
            marker = (self.symbol("\u203a", fallback=">") + " ", BLUE)  # a single right angle mark
        label = element.label if isinstance(element.label, Text) else Text.from_markup(element.label or "")
        lines = [Text.assemble(marker, label)]
        if not done and (note := element.metadata.get("note")):
            lines.append(Text("  " + note, style=GRAY))
        return lines

    def _message(self, element: Input | Menu[Any]) -> list[RenderableType]:
        if element.valid is False and element.validation_message:
            return [Text("  " + element.validation_message.removeprefix("Value error, "), style="yellow")]
        return []

    def _keys(self, filtering: bool = False, boxes: bool = False) -> Text:
        arrows, dot = self.symbol("↑/↓", fallback="Up/Down"), self.symbol("·", fallback="-")
        if boxes:
            return Text(f"  {arrows} move {dot} Space check {dot} Enter confirm", style=GRAY)
        typing = f" {dot} type to filter" if filtering else ""
        return Text(f"  {arrows} choose{typing} {dot} Enter confirm", style=GRAY)

    def _edit_keys(self) -> Text:
        dot = self.symbol("·", fallback="-")
        return Text(f"  {self.symbol('→', fallback='Right')} edit {dot} Enter confirm", style=GRAY)

    @override
    def render_input(
        self, element: Input, is_active: bool = False, done: bool = False, parent: Element | None = None
    ) -> RenderableType:
        title = self._title(element, done)
        if getattr(element, "cancelled", False):  # Field and Picker say so; rich-toolkit keeps it private
            return rich.console.Group(*title, Text("  " + element.text, style=f"{GRAY} strike"), "")
        if done:
            return rich.console.Group(
                *title, Text("  " + (element.value or element.placeholder or "(none)"), style=GRAY), ""
            )
        value = Text("  " + element.text) if element.text else Text("  ") + Text(element.placeholder or " ", GRAY)
        keys = [] if element.text or not element.default else [self._edit_keys()]  # only when → does something
        return rich.console.Group(*title, value, *self._message(element), *keys)

    @override
    def render_progress(
        self, element: Progress, is_active: bool = False, done: bool = False, parent: Element | None = None
    ) -> RenderableType:
        """`with ui.progress("Checking instruments…", transient=True):` while something takes time. The spinner turns
        into a green ◆ when done, or a red ■ after `set_error`; `transient=True` takes the line away when done. With
        `inline_logs=True`, each `log()` line shows in gray under the title. Metadata: `bar`, a function the style
        calls each time it draws, for how far along the wait is (0 to 1) and the words after the bar, and `detail`, a
        hint under it all, as `print` gives."""
        if element.is_error:
            marker = (self.symbol("■", fallback="x") + " ", "red")
        elif done:
            marker = (self.symbol("◆", fallback="*") + " ", "green")
        else:
            frames = SPINNER[0] if self.symbol(SPINNER[0], fallback="") else SPINNER[1]
            marker = (frames[self.animation_counter % len(frames)] + " ", BLUE)
        # `logs` fills only with inline_logs=True; else each log() line becomes the message
        message = element.title if element.logs else element.current_message
        lines: list[RenderableType] = [Text.assemble(marker, message)]
        if element.logs:
            lines += [Text.assemble("  ", (str(log.text), GRAY)) for log in element.logs]
        bar: Callable[[], tuple[float, str]] | None = element.metadata.get("bar")
        if bar is not None:
            lines.append(_Bar(bar, (self.symbol("━", fallback="#"), self.symbol("─", fallback="-"))))
        if detail := element.metadata.get("detail"):
            lines.append(Text.assemble("  ", hint(detail), style=GRAY))
        return rich.console.Group(*lines)

    @override
    def render_menu(
        self, element: Menu[Any], is_active: bool = False, done: bool = False, parent: Element | None = None
    ) -> RenderableType:
        """Like every block: a mark and a label, the options under it, each with ● (under the cursor) or ○, like clack;
        boxes (`multiple`) show ■ (checked) or □. Metadata: `hints` (name -> gray text after it), `columns` (hints are
        data shown on every row; else descriptions, shown only under the cursor), `gap` (a blank line before this
        option: the way out), `adds` (option names that add 1 to the list: + in place of ○), `alone` (the box that
        cannot share, under an "or" line), `vanish` (a menu that comes back goes away after a pick)."""
        title = self._title(element, done)
        if element.multiple:
            chosen = element.result_display_name
        else:
            chosen = element.options[element.selected]["name"] if element.options else ""
        if getattr(element, "cancelled", False):  # Field and Picker say so; rich-toolkit keeps it private
            return rich.console.Group(*title, Text("  " + chosen, style=f"{GRAY} strike"), "")
        if done:
            return (
                rich.console.Group()
                if element.metadata.get("vanish")
                else rich.console.Group(*title, Text("  " + chosen, style=GRAY), "")
            )
        hints: dict[str, str] = element.metadata.get("hints") or {}
        columns = bool(element.metadata.get("columns"))
        gap: int | None = element.metadata.get("gap")
        alone: int | None = element.metadata.get("alone")
        adds: Collection[str] = element.metadata.get("adds") or ()
        width = max((len(option["name"]) for option in element.options), default=0)
        lines = list(title)
        if element.allow_filtering:
            lines[0] = Text.assemble(lines[0], " ", element.text)  # what the person types filters the list
            if not element.options:
                lines.append(Text("  No match", style=GRAY))
        start, end = element.visible_options_range
        for index in range(start, end):
            name = element.options[index]["name"]
            active = index == element.selected
            if index == gap:
                lines.append(Text(""))
            if index == alone:
                lines.append(Text("    or", style=GRAY))
            if element.multiple:
                on = element.is_option_checked(index)
                mark, color = (
                    (self.symbol("■", fallback="x") if on else self.symbol("□", fallback="_")),
                    BLUE if on else GRAY,
                )
            elif name in adds:
                mark, color = self.symbol("+", fallback="+"), BLUE if active else GRAY
            else:
                mark = self.symbol("●", fallback=">") if active else self.symbol("○", fallback=" ")
                color = BLUE if active else GRAY
            line = Text.assemble("  ", (mark + " ", color), (name, f"bold {BLUE}" if active else ""))
            hint = hints.get(name, "")
            if hint and (columns or active):  # a column of data on every row; a description only under the cursor
                line.append(" " * (width - len(name) + 4) + hint, style=GRAY)
            lines.append(line)
        lines.append(self._keys(element.allow_filtering, element.multiple))
        return rich.console.Group(*lines, *self._message(element))


RUN = re.compile(r"\b(?:[Rr]un|[Pp]ress) (.+?) to ")


def hint(words: str) -> Text:
    """A line under a message. Hints read "Run <command> to <goal>" (or "Press <key> to <goal>"), as git's do; the
    command is bold, so it stands out in the gray line."""
    text = Text(words)
    for match in RUN.finditer(words):
        text.stylize("bold", *match.span(1))
    return text


@dataclass(frozen=True)
class _Bar:
    """A progress's bar, as wide as the line leaves it after the words, then the words. With under 10 columns left,
    the words alone. It asks `how_far` each time it is drawn, so it follows the window and the time. The last column
    stays empty: a terminal takes a line that fills it as wrapped, and shows the next line after it."""

    how_far: Callable[[], tuple[float, str]]
    cells: tuple[str, str]
    """What fills the bar so far, and the rest of it."""

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> Generator[Text]:
        fraction, words = self.how_far()
        width = options.max_width - cell_len(words) - 5
        if width < 10:
            yield Text("  " + words)
            return
        filled = round(width * min(max(fraction, 0), 1))
        yield Text.assemble("  ", (self.cells[0] * filled, BLUE), (self.cells[1] * (width - filled), GRAY), "  ", words)


def grid(*styles: str, headings: tuple[str, ...] | None = None) -> Table:
    """Rows with no box lines and 2 spaces between columns, 1 style per column; gray headings when given. Every
    table in vxl is made here."""
    table = Table(box=None, show_header=headings is not None, header_style=GRAY, padding=(0, 2, 0, 0), show_edge=False)
    for index, style in enumerate(styles):
        table.add_column(headings[index] if headings else "", style=style)
    return table


# === --help ===


class Help:
    """--help for a vxl group or command: usage, the description, commands and flags in groups, examples, docs."""

    def help_page(self, ui: RichToolkit, ctx: Any) -> None:
        raise NotImplementedError

    def format_help(self, ctx: Any, formatter: Any) -> None:
        ui = toolkit()
        with ui.console.capture() as capture:
            self.help_page(ui, ctx)
        formatter.write(capture.get())

    def shown(self, ctx: Any, kind: str) -> list[Any]:
        return [
            p
            for p in self.get_params(ctx)  # type: ignore[attr-defined] (a Click command)
            if p.param_type_name == kind and not getattr(p, "hidden", False) and p.name != "help"
        ]

    @staticmethod
    def heading(ui: RichToolkit, text: str) -> None:
        ui.print(Text(f"{text}:", style=f"bold {BLUE}"))

    @staticmethod
    def rows(ui: RichToolkit, rows: list[tuple[str, str]], right_style: str = "") -> None:
        table = grid("bold", right_style)
        table.columns[0].no_wrap = True
        for left, right in rows:
            table.add_row(left, right)
        ui.print(Padding(table, (0, 0, 1, 2), expand=False))

    def usage(self, ui: RichToolkit, ctx: Any, tail: str = "") -> None:
        words = [ctx.command_path]
        for argument in self.shown(ctx, "argument"):
            name = argument.metavar or argument.name.upper()
            words.append(name if argument.required else f"[{name}]")
        if self.shown(ctx, "option"):
            words.append("[OPTIONS]")
        ui.print(Text.assemble(("Usage:", "bold"), " ", (" ".join([*words, tail]).rstrip(), "bold")))
        ui.print_line()

    def options(self, ui: RichToolkit, ctx: Any) -> None:
        if arguments := self.shown(ctx, "argument"):
            self.heading(ui, "Arguments")
            self.rows(ui, [(a.metavar or a.name.upper(), getattr(a, "help", "") or "") for a in arguments])
        panels: dict[str, list[tuple[str, str]]] = {}
        for param in self.shown(ctx, "option"):
            flags: list[str] = [*param.opts, *param.secondary_opts]
            names = ", ".join(sorted(flags, key=len))
            metavar = f" {param.metavar}" if getattr(param, "metavar", None) else ""
            panel = getattr(param, "rich_help_panel", None) or "Options"
            panels.setdefault(panel, []).append((names + metavar, param.help or ""))
        for title, rows in sorted(panels.items(), key=lambda item: item[0] == "Options"):
            self.heading(ui, title)
            self.rows(ui, rows)

    @staticmethod
    def paragraphs(ui: RichToolkit, text: str | None) -> None:
        for paragraph in (text or "").strip().split("\n\n"):
            if paragraph.strip():
                ui.print(" ".join(paragraph.split()))
                ui.print_line()

    def tail(self, ui: RichToolkit) -> None:
        """The examples are the command's epilog (Typer's `epilog=`): 1 per line, `command  # what it does`."""
        lines = [line.strip() for line in (self.epilog or "").splitlines() if line.strip()]  # type: ignore[attr-defined]
        if lines:
            self.heading(ui, "Examples")
            rows = [(command.strip(), "# " + note.strip()) for command, _, note in (x.partition(" # ") for x in lines)]
            self.rows(ui, rows, right_style=GRAY)
        link = Text.assemble(("Documentation:", "bold"), f" {DOCS}")
        ui.console.print(link, soft_wrap=True)  # the toolkit wraps every line; a link stays whole to stay clickable


class Group(Help, typer.core.TyperGroup):
    @override
    def resolve_command(self, ctx: Any, args: list[str]) -> Any:
        """The command the person runs titles the mark, when the program has no title of its own."""
        name, command, rest = super().resolve_command(ctx, args)
        if ctx.parent is None and MARK.title is None and name:
            MARK.title = name.capitalize()
        return name, command, rest

    def help_page(self, ui: RichToolkit, ctx: Any) -> None:
        if ctx.parent is None:  # the root: the mark and the tagline (its docstring) above the usage
            ui.print_title(NAME)
            ui.print_line()
            self.paragraphs(ui, self.help)
            self.usage(ui, ctx, "[COMMAND]")
        else:
            self.usage(ui, ctx, "[COMMAND]")
            self.paragraphs(ui, self.help)
        names = self.list_commands(ctx)
        rows = [
            (name, command.get_short_help_str(limit=80)) for name in names if (command := self.get_command(ctx, name))
        ]
        self.heading(ui, "Commands")
        self.rows(ui, rows)
        self.options(ui, ctx)
        self.tail(ui)


class Command(Help, typer.core.TyperCommand):
    def help_page(self, ui: RichToolkit, ctx: Any) -> None:
        if ctx.parent is None:  # a program of 1 command: the mark above the usage, as on a group's root
            ui.print_title(NAME)
            ui.print_line()
        self.usage(ui, ctx)
        self.paragraphs(ui, self.help)
        self.options(ui, ctx)
        self.tail(ui)


def _show_version(ctx: typer.Context, value: bool) -> None:
    if value and not ctx.resilient_parsing:
        toolkit().print(f"{ctx.find_root().info_name} {MARK.version}")
        raise typer.Exit


Version = Annotated[
    bool,
    typer.Option("--version", callback=_show_version, is_eager=True, expose_value=False, help="Show Voxel's version"),
]
"""--version, on the program's root: its callback, or its command when it has only 1."""


class App(typer.Typer):
    """A program. `prog` is its name as people type it, and `package` the installed package whose version it shows.
    `title` follows the program's name in the mark of every command; without it, the name of the command that runs
    does. The rest is Typer's: `cls` is the class of the group of commands, a `Group` unless given."""

    def __init__(
        self,
        prog: str,
        *,
        package: str,
        title: str | None = None,
        cls: type[typer.core.TyperGroup] | None = None,
        context_settings: dict[str, Any] | None = None,
        **settings: Any,
    ) -> None:
        help_names = {"help_option_names": ["-h", "--help"]}
        super().__init__(cls=cls or Group, context_settings=help_names | (context_settings or {}), **settings)
        self.prog, self.package, self.title = prog, package, title

    @override
    def command(
        self, name: str | None = None, *, cls: type[typer.core.TyperCommand] | None = None, **settings: Any
    ) -> Callable[[CommandFunctionType], CommandFunctionType]:
        """A command, with Voxel's --help unless `cls` says otherwise."""
        return super().command(name, cls=cls or Command, **settings)

    def run(self) -> NoReturn:
        """Run the program and end it: a `CommandError` as its message, its cause and its hint; a usage error with the
        way to the help; Ctrl+C as "Cancelled." with exit code 130."""
        MARK.title, MARK.version = self.title, version(self.package)
        ui = toolkit()
        try:
            code = self(prog_name=self.prog, standalone_mode=False)
        except CommandError as stop:
            ui.print(str(stop), mark="error", cause=error_chain(stop)[1:], detail=stop.hint)
            raise SystemExit(stop.code) from None
        except typer.TyperException as error:  # Click's errors; a usage error (exit code 2) knows its command
            hint = getattr(error, "hint", None)
            if error.exit_code == 2 and not hint:
                ctx = getattr(error, "ctx", None)
                hint = f"Run {ctx.command_path if ctx else self.prog} -h to see help"
            ui.print(error.format_message(), mark="error", detail=hint)
            raise SystemExit(error.exit_code) from None
        except typer.Abort:
            code = 130
        if code == 130:  # Typer turns Ctrl+C into exit code 130 itself (typer/core.py), so it comes back as the code
            ui.print("Cancelled.", mark="error")
        raise SystemExit(code or 0)


# === Showing things ===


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


# === Answer types ===


def _name(text: str) -> str:
    if not text.strip():
        raise ValueError("Give a name")
    return text.strip()


def _folder(text: str) -> str:
    if not Path(text).expanduser().is_absolute():
        raise ValueError("Give a whole path, such as ~/data")
    return text


def _port(text: str) -> str:
    if not text.strip().isdigit() or not 1 <= int(text) <= 65535:
        raise ValueError("Give a port from 1 to 65535")
    return text.strip()


def _join_code(text: str) -> str:
    address, _, secret = text.strip().removeprefix("http://").rpartition("/")
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit() or len(secret.replace("-", "")) != 8:  # 8 letters, as invite makes them
        raise ValueError("Give the code that vxl lab invite printed, such as lab-host:8080/K7QF-2M9X")
    return text.strip().removeprefix("http://")


Name = Annotated[str, AfterValidator(_name)]
JoinCode = Annotated[str, AfterValidator(_join_code)]
"""A join code as `vxl lab invite` prints it: the lab's address, then the secret, such as lab-host:8080/K7QF-2M9X."""
Folder = Annotated[str, AfterValidator(_folder)]
Port = Annotated[str, AfterValidator(_port)]


def message(error: ValidationError) -> str:
    """The first problem, as the check said it."""
    return error_message(error.errors()[0])


def validate(kind: Any, text: str) -> str:
    """`text` as `kind`; raises ValidationError."""
    return TypeAdapter(kind).validate_python(text)


def fresh(kind: Any, taken: Collection[str]) -> Any:
    """`kind`, and not in use yet."""

    def unused(value: str) -> str:
        if value in taken:
            raise ValueError(f"{value} is in use already")
        return value

    return Annotated[kind, AfterValidator(unused)]


# === Asking ===


NoInput = Annotated[bool, typer.Option("--no-input", help="Ask nothing: use the defaults, and stop if one is missing")]
"""--no-input, on every command that can ask."""
Json = Annotated[bool, typer.Option("--json", help="Print the data as JSON; ask nothing")]
"""--json, on every command that prints data."""
Yes = Annotated[bool, typer.Option("--yes", help="Remove without asking; needed without a person")]
"""--yes, on every command that removes."""


class CommandError(Exception):
    """The command cannot go on. main() prints `text` with a red mark and `hint` under it, then exits with `code`: 2
    when it cannot run as asked (a name, a flag or a file that is not there), 1 when it ran and found problems."""

    def __init__(self, text: str, hint: str | None = None, code: int = 2) -> None:
        super().__init__(text)
        self.hint, self.code = hint, code


class MissingFlagError(CommandError):
    """A question with no answer and no person to ask: the flag that answers it."""

    def __init__(self, flag: str) -> None:
        super().__init__(f"Give {flag}", "With --no-input, no terminal or CI=true, nothing is asked.")


class FlagError(typer.BadParameter):
    """A bad flag; `hint` replaces the usual "Run vxl setup -h to see help" line."""

    def __init__(self, text: str, flag: str, hint: str | None) -> None:
        super().__init__(text, param_hint=f"'{flag}'")
        self.hint = hint


def bad(flag: str, text: str, hint: str | None = None) -> typer.BadParameter:
    return FlagError(text, flag, hint)


def flag_of(key: str) -> str:
    """A flag's name from its answer's key: station_name -> --station-name."""
    return "--" + key.replace("_", "-")


def checked(flag: str, kind: Any, value: str) -> str:
    """A flag's value gets the same check as a typed answer."""
    try:
        return validate(kind, value)
    except ValidationError as error:
        raise bad(flag, message(error)) from None


def pairs(values: list[str] | None, flag: str, shape: str) -> list[tuple[str, str]]:
    """Flag values such as camera_1=tcp://10.0.0.12:5555, as (key, value)."""
    found = []
    for value in values or []:
        key, sep, rest = value.partition("=")
        if not sep or not key or not rest:
            raise bad(flag, f"{value!r} is not {shape}")
        found.append((key, rest))
    return found


def interactive(no_input: bool = False) -> bool:
    """A person can answer: a terminal, no --no-input, and not in CI."""
    terminal = sys.stdin.isatty() and sys.stdout.isatty()
    return not no_input and terminal and os.environ.get("CI", "").lower() not in ("1", "true")


def alone(ctx: typer.Context, flags: dict[str, Any]) -> None:
    """A group's own flags (vxl setup --station, vxl instrument --json) go with the group alone, not a subcommand."""
    if ctx.invoked_subcommand and (used := [flag for flag, value in flags.items() if value not in (None, False, [])]):
        raise bad(
            used[0], f"it goes with {ctx.command_path} alone, not with {ctx.command_path} {ctx.invoked_subcommand}"
        )


class Field(Input):
    """A text box where → on an empty box puts the gray default in the box, to edit it (like fish and PowerShell take
    a gray suggestion). Enter alone still takes the default; typing still replaces it. A placeholder word such as
    "new" is not a default, so → does nothing there. `RichToolkit.input` always makes a plain `Input`, so the box is
    made here, the way rich-toolkit's examples use elements directly. `cancelled`: the person pressed Ctrl+C."""

    cancelled = False

    @override
    def on_cancel(self) -> None:
        super().on_cancel()
        self.cancelled = True

    @override
    def handle_key(self, key: str) -> None:
        if key == self.RIGHT_KEY and not self.text and self.default:
            for char in self.default:  # typed in, so the cursor goes to its end
                super().handle_key(char)
            return
        super().handle_key(key)


class Picker(Menu[Any]):
    """A menu that says when the person pressed Ctrl+C (`cancelled`), as `Field` does, so the style can strike it."""

    cancelled = False

    @override
    def on_cancel(self) -> None:
        super().on_cancel()
        self.cancelled = True


class Checkboxes(Picker):
    """A menu of boxes: Space checks or unchecks the box under the cursor, and Enter takes the checked boxes; at least
    1 must be checked. Metadata `alone`: the index of the box that cannot share, which shows under an "or" line.
    Checking it unchecks the others, and checking another unchecks it, so there is no error to show; GOV.UK's
    checkboxes do the same for "None" (https://design-system.service.gov.uk/components/checkboxes/)."""

    def __init__(self, label: str, options: list[Option[Any]], checked: Collection[Any], **kwargs: Any) -> None:
        super().__init__(label, options, multiple=True, **kwargs)
        self.checked = {index for index, option in enumerate(options) if option["value"] in checked}

    @override
    def handle_key(self, key: str) -> None:
        super().handle_key(key)
        if key != " ":
            return
        alone: int | None = self.metadata.get("alone")
        if alone is not None and self.selected in self.checked:
            self.checked = {alone} if self.selected == alone else self.checked - {alone}
        if self.valid is False:  # the error goes as soon as a box is checked
            self.on_validate()

    @property
    @override
    def validation_message(self) -> str | None:
        return "Check at least 1 box" if self.valid is False else None


class _Check:
    """A TypeAdapter as rich-toolkit's `Validator`, which names its argument (TypeAdapter's is positional-only)."""

    def __init__(self, adapter: TypeAdapter[Any]) -> None:
        self.adapter = adapter

    def validate_python(self, value: Any) -> Any:
        return self.adapter.validate_python(value)


def _run(element: Field | Picker) -> Any:
    try:
        return element.ask()
    except SystemExit:  # rich-toolkit's elements call exit() on Ctrl+C, and exit() closes sys.stdin
        if sys.stdin.closed:  # the keyboard stays open (fd 0): a shell goes on after a cancelled picker
            encoding = sys.__stdin__.encoding if sys.__stdin__ else None
            sys.stdin = open(0, encoding=encoding, closefd=False)  # noqa: SIM115
        raise KeyboardInterrupt from None


def pick(
    ui: RichToolkit,
    label: str,
    options: list[tuple[Any, str, str]],
    default: Any,
    typed: str | None = None,
    **look: Any,
) -> Any:
    """A menu, with a person. `options`: (value, name, hint). Hints are descriptions, shown only under the cursor;
    `columns=True`: they are data, shown on every row. `gap`: a blank line before this option, above the way out.
    `adds`: names of options that add 1 to the list. `vanish`: a menu that comes back goes away after a pick.
    `typed`: a Filter line; typing narrows the list to names that hold the text, case ignored. The menu starts with
    `typed` typed in."""
    hints = {name: hint for _, name, hint in options if hint}
    choices = [Option({"value": value, "name": name}) for value, name, _ in options]
    box = Picker(
        label, choices, style=ui.style, default=default, hints=hints, allow_filtering=typed is not None, **look
    )
    if typed:  # rich-toolkit has no setting for text typed in at the start: type it in
        for char in typed:
            box.handle_key(char)
        shown = [option["value"] for option in box.options]  # the cursor goes on the default when it is shown
        box.selected = shown.index(default) if default in shown else 0
    return _run(box)


def pick_many(
    ui: RichToolkit, label: str, options: list[tuple[Any, str, str]], checked: Collection[Any], alone: Any = None
) -> frozenset[Any]:
    """Checkboxes, with a person. `options`: (value, name, hint), each hint on its row. `checked`: the values checked at
    the start. `alone`: the value of the box that cannot share."""
    hints = {name: hint for _, name, hint in options if hint}
    choices = [Option({"value": value, "name": name}) for value, name, _ in options]
    values = [value for value, _, _ in options]
    where = values.index(alone) if alone in values else None
    box = Checkboxes(label, choices, checked, style=ui.style, hints=hints, columns=True, alone=where)
    return frozenset(_run(box))


def confirm(ui: RichToolkit, label: str, default: bool, yes_hint: str = "") -> bool:
    """A yes-or-no question, with a person. The default answer comes first; `yes_hint` says what Yes does."""
    yes, no = (True, "Yes", yes_hint), (False, "No", "")
    return pick(ui, label, [yes, no] if default else [no, yes], default)


def menu(ui: RichToolkit, label: str, rows: list[tuple[Any, str, str]], add: tuple[Any, str]) -> tuple[str, str]:
    """A list that comes back after each job: its rows with their data, the add item, a gap, and Exit. Returns the
    picked row's value, `add[0]`, or ("exit", "") for Exit: each a (kind, name) pair."""
    options = [*rows, (add[0], add[1], "")]
    gap = len(options)
    options.append((("exit", ""), "Exit", ""))
    return pick(ui, label, options, options[0][0], columns=True, gap=gap, adds={add[1]}, vanish=True)


def jobs(ui: RichToolkit, name: str, choices: list[tuple[Any, str, str]]) -> Any:
    """The jobs for 1 row of a menu, a gap, and Back. `choices`: (value, name, description under the cursor). Values
    are (kind, name) pairs, like `menu`'s; Back is ("back", "")."""
    return pick(ui, name, [*choices, (("back", ""), "Back", "")], choices[0][0], gap=len(choices))


def review[T](
    ui: RichToolkit,
    person: bool,
    given: dict[str, Any],
    defaults: dict[str, Any],
    ask: Callable[["Form"], tuple[Path, T] | None],
) -> tuple["Form", T] | None:
    """A command that writes: `ask` asks the questions, shows what it will write, and returns the file and what it
    made, or None when nothing changes. Then 1 "Write …?". No asks every question again, with the answers as the
    defaults; when flags gave every answer, there is nothing to ask again, so No ends it. Returns the last Form and
    what `ask` made, or None when nothing is to be written."""
    while True:
        form = Form(ui, person, given, defaults)
        if (made := ask(form)) is None:
            return None
        target, value = made
        if not person or confirm(ui, f"Write {called(target)}?", True):
            return form, value
        if not form.asked:
            ui.print("Nothing written.", mark="info")
            return None
        defaults = form.answers


@dataclass(frozen=True)
class Question:
    """1 question, written once. `key` names the answer, its default, and its flag (--key, with - for _); an
    argument is named by its metavar. `kind` is the answer's Pydantic type. `choices` gives the answers that shell
    completion offers."""

    key: str
    label: str
    help: str
    kind: Any = str
    panel: str = "Options"
    metavar: str | None = None
    note: str | None = None
    placeholder: str | None = None
    shape: Literal["text", "switch", "many", "argument"] = "text"
    choices: Callable[[], Collection[str]] | None = None

    @property
    def flag(self) -> str:
        return (self.metavar or self.key.upper()) if self.shape == "argument" else flag_of(self.key)

    def option(self) -> Any:
        """The flag, for the command's signature: `name: Annotated[str | None, NAME.option()] = None`."""
        complete = completer(self.choices) if self.choices else None
        if self.shape == "argument":
            return typer.Argument(metavar=self.metavar, help=self.help, autocompletion=complete)
        names = f"{self.flag}/--no-{self.flag[2:]}" if self.shape == "switch" else self.flag
        return typer.Option(
            names, metavar=self.metavar, help=self.help, rich_help_panel=self.panel, autocompletion=complete
        )


def completer(choices: Callable[[], Collection[str]]) -> Callable[[str], list[str]]:
    """Shell completion: the choices that start with what the person typed."""

    def complete(incomplete: str) -> list[str]:
        return [choice for choice in choices() if choice.startswith(incomplete)]

    return complete


class Form:
    """1 run of a command's questions. `person`: someone can answer. `given` holds the flags and arguments, by key.
    `defaults` are the answers in the boxes: the file as it is, or the answers before a No to "Write?". `answers`
    collects every answer, by key; `asked` says whether a person answered any. `Form(ui)` asks 1 question of a
    person, with no flags and no defaults."""

    def __init__(
        self,
        ui: RichToolkit,
        person: bool = True,
        given: dict[str, Any] | None = None,
        defaults: dict[str, Any] | None = None,
    ) -> None:
        self.ui, self.person, self.given, self.defaults = ui, person, given or {}, defaults or {}
        self.answers: dict[str, Any] = {}
        self.asked = False

    def flag(self, question: Question) -> Any:
        """The flag's value, or None when it is not given."""
        value = self.given.get(question.key)
        return None if value in (None, []) else value

    def default(self, key: str, fallback: Any) -> Any:
        value = self.defaults.get(key)
        return fallback if value is None else value

    def text(self, question: Question, default: str | None = None, note: str | None = None, kind: Any = None) -> str:
        """`note` replaces the question's note; `kind` its type, for a check made from earlier answers."""
        kind = kind or question.kind
        if (value := self.flag(question)) is not None:
            answer = checked(question.flag, kind, str(value))
        else:
            start = self.default(question.key, default)
            answer = self.input(question.label, start, kind, question.flag, note or question.note, question.placeholder)
        self.answers[question.key] = answer
        return answer

    def input(
        self,
        label: str,
        default: str | None,
        kind: Any,
        flag: str,
        note: str | None = None,
        placeholder: str | None = None,
    ) -> str:
        """1 text answer, not kept in `answers`. `default` None: an answer is needed. "" with a placeholder: Enter means
        what the placeholder says. A default shows in gray; the placeholder only stands in for an empty default."""
        if not self.person:
            if default is None:
                raise MissingFlagError(flag)
            return validate(kind, default)
        self.asked = True
        adapter = TypeAdapter(kind)
        box = Field(
            label=label,
            default=default or "",
            placeholder=None if default else placeholder,
            validator=_Check(adapter),
            style=self.ui.style,
            note=note,
        )
        return adapter.validate_python(_run(box))

    def choose(self, key: str, label: str, options: list[tuple[Any, str, str]], default: Any, **look: Any) -> Any:
        """A question with no flag of its own. A default that is not an option falls back to `default`."""
        values = [value for value, _, _ in options]
        start = self.default(key, default)
        start = start if start in values else default
        answer = pick(self.ui, label, options, start, **look) if self.person else start
        self.asked = self.asked or self.person
        self.answers[key] = answer
        return answer

    def choose_many(
        self,
        key: str,
        label: str,
        options: list[tuple[Any, str, str]],
        default: Collection[Any],
        alone: Any = None,
    ) -> frozenset[Any]:
        """Checkboxes with no flag of their own: `pick_many`. `default`: the values checked at the start, when
        `defaults` has none for `key`. Values that are not options are left out."""
        values = [value for value, _, _ in options]
        start = frozenset(value for value in self.default(key, default) if value in values)
        answer = pick_many(self.ui, label, options, start, alone) if self.person else start
        self.asked = self.asked or self.person
        self.answers[key] = answer
        return answer

    def yes(self, key: str, label: str, default: bool) -> bool:
        return self.choose(key, label, [(True, "Yes", ""), (False, "No", "")], default)


# === Editing files ===


def edit(
    ui: RichToolkit,
    person: bool,
    files: dict[str, str],
    folder: str,
    check: Callable[[Path, dict[str, str]], bool],
    show: Callable[[dict[str, str]], None],
    target: Path,
) -> dict[str, str] | None:
    """Edits copies of `files` (name -> text) in a temporary `folder` until they pass `check`, shows the changes, and
    asks before saving. Returns the texts to save, or None when nothing is saved: no change, or the person chose
    Cancel or No. Stops (exit 1) on an editor error, or on problems with no `person` to choose. The editor is
    $VISUAL, else $EDITOR, else vi; it may be a script, so it runs with or without a person."""
    editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
    keep = "keep the old file" if len(files) == 1 else "keep the old files"
    with tempfile.TemporaryDirectory(prefix=f"{target.stem}-") as temp:
        root = Path(temp) / folder
        root.mkdir(parents=True, exist_ok=True)
        paths = {name: root / name for name in files}
        for name, path in paths.items():
            path.write_text(files[name])
        while True:
            if subprocess.run([*editor, *map(str, paths.values())], check=False).returncode != 0:  # noqa: S603 (the person's own editor)
                raise CommandError(f"{editor[0]} stopped with an error. Nothing saved.", code=1)
            new = {name: path.read_text() for name, path in paths.items()}
            if new == files:
                ui.print("No changes.", mark="info")
                return None
            if not check(root, new):
                ui.print_line()
                if not person:
                    raise CommandError("Nothing saved.", code=1)
                if not pick(ui, "What now?", [(True, "Edit again", ""), (False, "Cancel", keep)], True):
                    ui.print("Nothing saved.", mark="info")
                    return None
                continue
            show(new)
            if not person or confirm(ui, f"Write {called(target)}?", True):
                return new
            ui.print(Text("  Opening the editor again, with your changes.", style=GRAY))
            ui.print_line()
