"""The style of every vxl command, and the toolkit that uses it.

`Style` is a rich-toolkit style: the program's mark at the start of a command that asks (rich-toolkit's
`render_context_enter`), message lines with a mark, and the Vite+ look for questions. A question shows a blue angle
mark while it is open and a gray ◇ with the answer when done; a note goes right under it. Options show ● under the
cursor and ○ on the rest; a description shows only under the cursor. Errors get a yellow ▲, Ctrl+C a red ■. A wait
shows a blue spinner in place of the mark. `Group` and `Command` print --help in the same style, the way
Click formats help: by overriding `format_help`.

Messages, questions and the mark go to stderr; data (lists, files, values, JSON) goes to stdout, as clig.dev asks."""

import re
from typing import TYPE_CHECKING, Any, override
from unittest.mock import patch

import rich.console
import rich_toolkit.styles.base as toolkit_style
import typer
import typer.core
from rich.console import RenderableType
from rich.padding import Padding
from rich.table import Table
from rich.text import Text
from rich_toolkit import RichToolkit
from rich_toolkit.element import CursorOffset, Element
from rich_toolkit.input import Input
from rich_toolkit.menu import Menu
from rich_toolkit.progress import Progress
from rich_toolkit.styles.base import BaseStyle

if TYPE_CHECKING:
    from collections.abc import Collection

GRAY = "bright_black"
BLUE = "bright_blue"
SPINNER = ("◒◐◓◑", "-\\|/")  # clack's frames; without Unicode, the old ASCII spinner
MARKS = {  # message kind: (mark, mark without Unicode, color)
    "done": ("◆", "*", "green"),
    "info": ("●", "-", BLUE),
    "warn": ("▲", "!", "yellow"),
    "error": ("■", "x", "red"),
}


NAME: str = ""
"""The program's name in the mark. The program sets it, with :data:`LOGO` and :data:`DOCS`."""
LOGO: tuple[tuple[str, str], ...] = ()
"""The blocks of the mark before the name, each a character and its color."""
DOCS: str = ""
"""The link at the end of every --help; none when empty."""
COMMAND: str | None = None
"""The command the person ran (setup, instrument, …), for the mark. The root callback sets it, as Typer's docs share
state from a callback."""


def toolkit(logo: bool = False, json: bool = False) -> RichToolkit:
    """The toolkit every command asks and prints through. `logo`: the command asks a person, so the mark comes
    first. `json`: --json; messages are left out and `ui.output(data)` writes JSON. Ctrl+C reaches main(), which says
    "Cancelled."."""
    return RichToolkit(style=Style(logo), handle_keyboard_interrupts=False, mode="json" if json else "human")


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

    def __init__(self, logo: bool = False) -> None:
        # rich-toolkit asks the terminal for its background and text colors, and waits 1 s for each answer that does
        # not come. It uses them only to fade log lines under a progress, which vxl does not show: its defaults do.
        with patch.multiple(
            toolkit_style, get_terminal_background_color=_default_color, get_terminal_text_color=_default_color
        ):
            super().__init__()
        self.console.stderr = True  # messages and questions; data goes to stdout
        self.logo = logo

    def render_context_enter(self) -> RenderableType | None:
        """The mark and the command word in gray, after a blank line, with a blank line under it."""
        return (
            rich.console.Group(Text(""), self.brand(COMMAND.capitalize() if COMMAND else ""), Text(""))
            if self.logo
            else None
        )

    def render_context_exit(self) -> RenderableType | None:
        return None

    def empty_line(self) -> RenderableType:
        return ""

    def render_element(
        self, element: Any, is_active: bool = False, done: bool = False, parent: Element | None = None, **metadata: Any
    ) -> RenderableType:
        """`ui.print_title(NAME)` shows the mark after a blank line (the root --help).
        `ui.print(message, mark="done")` shows a message line; `detail=` adds a gray line under it."""
        if metadata.get("title"):
            return rich.console.Group(Text(""), self.brand())
        if kind := metadata.get("mark"):
            symbol, fallback, color = MARKS[kind]
            line = Text.assemble((self.symbol(symbol, fallback=fallback) + " ", color), element)
            if kind == "error":
                line.stylize("red", 2)
            detail = metadata.get("detail")
            return rich.console.Group(line, Text.assemble("  ", hint(detail), style=GRAY)) if detail else line
        return super().render_element(element, is_active, done, parent, **metadata)

    def brand(self, word: str = "") -> Text:
        """The :data:`LOGO` blocks in 1 line, then :data:`NAME`, then `word` in the terminal's gray (it follows a light
        or dark theme). Without Unicode, only the words."""
        blocks = [(self.symbol(block, fallback=""), color) for block, color in LOGO]
        name = Text.assemble(*blocks, "  " if blocks and blocks[0][0] else "", (NAME, "bold"))
        return name.append(f" {word}", style=GRAY) if word else name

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

    def _keys(self, filtering: bool = False) -> Text:
        arrows, dot = self.symbol("↑/↓", fallback="Up/Down"), self.symbol("·", fallback="-")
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
        `inline_logs=True`, each `log()` line shows in gray under the title."""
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
        return rich.console.Group(*lines)

    @override
    def render_menu(
        self, element: Menu[Any], is_active: bool = False, done: bool = False, parent: Element | None = None
    ) -> RenderableType:
        """Like every block: a mark and a label, the options under it, each with ● (under the cursor) or ○, like clack.
        Metadata: `hints` (name -> gray text after it), `columns` (hints are data shown on every row; else descriptions,
        shown only under the cursor), `gap` (a blank line before this option: the way out), `adds` (option names that
        add 1 to the list: + in place of ○), `vanish` (a menu that comes back goes away after a pick)."""
        title = self._title(element, done)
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
            if name in adds:
                mark = self.symbol("+", fallback="+")
            else:
                mark = self.symbol("●", fallback=">") if active else self.symbol("○", fallback=" ")
            line = Text.assemble("  ", (mark + " ", BLUE if active else GRAY), (name, f"bold {BLUE}" if active else ""))
            hint = hints.get(name, "")
            if hint and (columns or active):  # a column of data on every row; a description only under the cursor
                line.append(" " * (width - len(name) + 4) + hint, style=GRAY)
            lines.append(line)
        lines.append(self._keys(element.allow_filtering))
        return rich.console.Group(*lines, *self._message(element))


RUN = re.compile(r"\b(?:[Rr]un|[Pp]ress) (.+?) to ")


def hint(words: str) -> Text:
    """A line under a message. Hints read "Run <command> to <goal>" (or "Press <key> to <goal>"), as git's do; the
    command is bold, so it stands out in the gray line."""
    text = Text(words)
    for match in RUN.finditer(words):
        text.stylize("bold", *match.span(1))
    return text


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
        if DOCS:
            link = Text.assemble(("Documentation:", "bold"), f" {DOCS}")
            ui.console.print(link, soft_wrap=True)  # the toolkit wraps every line; a link stays whole to stay clickable


class Group(Help, typer.core.TyperGroup):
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
        self.usage(ui, ctx)
        self.paragraphs(ui, self.help)
        self.options(ui, ctx)
        self.tail(ui)
