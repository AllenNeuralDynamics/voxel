"""Asking, on top of rich-toolkit: what the toolkit does not do for a CLI.

`Question` writes a question once: the same line gives its prompt, its flag (or argument), its --help line, its answer
type, and the key of its answer and its default. `Form` is 1 run of a command's questions: a flag answers its question,
else the person answers, with the defaults in the box. With no person to ask (--no-input, no terminal, CI), a question
takes its default, or the command stops and names the flag to give. Menus and confirms only run with a person.

`CommandError` ends a command from anywhere: what is wrong and a hint; main() prints it the vxl way."""

import os
import sys
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, override

import typer
from pydantic import TypeAdapter, ValidationError
from rich_toolkit import RichToolkit
from rich_toolkit.input import Input
from rich_toolkit.menu import Menu, Option

from . import display
from .answers import message, validate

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
        if not person or confirm(ui, f"Write {display.called(target)}?", True):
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

    def yes(self, key: str, label: str, default: bool) -> bool:
        return self.choose(key, label, [(True, "Yes", ""), (False, "No", "")], default)
