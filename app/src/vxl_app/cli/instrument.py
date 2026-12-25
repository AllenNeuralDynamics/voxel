"""`vxl instrument`: the station's instruments, as folders `<name>.voxel` in the instruments folder of the Voxel home.
New instruments start from a template that a package ships, a copy of one, or a YAML file."""

import shutil
import sys
from importlib import resources
from importlib.resources.abc import Traversable
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import AfterValidator
from rich_toolkit import RichToolkit
from vxlib.cli import (
    GRAY,
    Command,
    CommandError,
    Form,
    Group,
    Json,
    MissingFlagError,
    NoInput,
    Question,
    Yes,
    alone,
    bad,
    completer,
    confirm,
    grid,
    interactive,
    jobs,
    menu,
    pick,
    review,
    toolkit,
)
from vxlib.domain.machine import instruments_dir
from vxlib.files import YamlDocument, atomic_write
from vxlib.issues import RejectedError

from vxl.instrument.folder import InstrumentFolder
from vxl_app.cli import computer
from vxl_app.cli.computer import Ident
from vxl_app.cli.console import try_devices
from vxl_app.settings import StationComputer
from vxlib import cli


class Templates:
    """Instrument templates loaded from a Python package or a YAML file."""

    @staticmethod
    def shipped(package: str = "vxl_spim") -> dict[str, Traversable]:
        """YAML templates in a package's templates folder, keyed by package/name."""
        if not all(part.isidentifier() for part in package.split(".")):
            return {}
        try:
            spec = find_spec(package)
        except ModuleNotFoundError as error:
            if error.name == package or (error.name and package.startswith(f"{error.name}.")):
                return {}
            raise
        if spec is None or spec.submodule_search_locations is None:
            return {}
        folder = resources.files(package) / "templates"
        if not folder.is_dir():
            return {}
        return {
            f"{package}/{file.name.removesuffix('.yaml')}": file
            for file in sorted(folder.iterdir(), key=lambda entry: entry.name)
            if file.name.endswith(".yaml") and file.is_file()
        }

    @classmethod
    def load(cls, template: str) -> dict[str, Any]:
        """A template by its shipped name, or from a YAML file at that path. Raise ``ValueError`` when neither
        exists."""
        package = template.rpartition("/")[0]
        resource = cls.shipped(package).get(template)
        if resource is not None:
            with resources.as_file(resource) as path:
                return YamlDocument.read(path).data
        path = Path(template)
        if path.is_file():
            return YamlDocument.read(path).data
        names = ", ".join(cls.shipped()) or "none"
        raise ValueError(f"No template '{template}'; shipped templates: {names}")

    @classmethod
    def describe(cls, name: str) -> str:
        """A shipped template's first comment line, which says what it describes."""
        first = cls.shipped()[name].read_text(encoding="utf-8").partition("\n")[0]
        return first.removeprefix("#").strip() if first.startswith("#") else ""


# The instrument code takes about 1 s to import, so each function below imports it when it runs: vxl -h stays fast.


def instrument_folder(name: str) -> Path:
    return instruments_dir() / f"{name}.voxel"


def instrument_names() -> list[str]:
    folder = instruments_dir()
    return sorted(path.stem for path in folder.glob("*.voxel")) if folder.is_dir() else []


complete_name = completer(instrument_names)
"""Shell completion of an instrument's name."""


def check_instrument(folder: Path) -> tuple[bool, list[Any]]:
    """Whether the instrument in `folder` can open (no fatal problem), and all its problems; each has loc, msg and
    code."""
    read = InstrumentFolder.read(folder)
    return read.ok, list(read.problems)


def create_instrument(template: dict[str, Any], name: str) -> list[Any]:
    """Writes a new instrument folder; returns its problems. Raises ValueError when the folder cannot be made."""
    try:
        return list(InstrumentFolder.create(template, name, instruments_dir()).problems)
    except RejectedError as error:
        raise ValueError(str(error)) from None


app = typer.Typer(
    add_completion=False,  # vxl itself has the completion options
    cls=Group,
    invoke_without_command=True,
    epilog="""
        vxl instrument  # Choose an instrument, or add one
        vxl instrument add demo --from vxl_spim/z-step  # Add an instrument from a template
        vxl instrument show demo rig.yaml  # Show 1 file of demo
    """,
)

NAME = Question(
    "name",
    "Instrument name",
    "The new instrument's name: letters, digits, _ and -",
    Ident,
    metavar="NAME",
    shape="argument",
)
FROM = Question(
    "from",
    "Start from",
    "A template such as vxl_spim/z-step, one of your instruments to copy, or a YAML file",
    metavar="<SOURCE>",
    choices=lambda: [*Templates.shipped(), *instrument_names()],
)
STATE = "state.json"  # the operator's saved settings: Voxel writes it at the first save in the station
FILES = {  # the files a person writes, with what each holds
    "rig.yaml": "devices, stage, optics and wiring",
    "default.yaml": "starting profiles and task defaults",
}
SHOWN = {**FILES, STATE: "the operator's saved settings, written by the station"}


def one_of(names: dict[str, str]) -> Any:
    """A file name that must be 1 of `names`."""

    def check(text: str) -> str:
        if text not in names:
            *first, last = names
            raise ValueError(f"Give {', '.join(first)} or {last}")
        return text

    return Annotated[str, AfterValidator(check)]


FILE = Question(
    "file",
    "Which file?",
    "rig.yaml or default.yaml; leave out to choose",
    one_of(FILES),
    metavar="FILE",
    shape="argument",
    choices=lambda: list(FILES),
)
SHOWN_FILE = Question(
    "file",
    "Which file?",
    "rig.yaml, default.yaml or state.json; leave out to choose",
    one_of(SHOWN),
    metavar="FILE",
    shape="argument",
    choices=lambda: list(SHOWN),
)
Instrument = Annotated[
    str | None,
    typer.Argument(
        metavar="NAME", help="An instrument of this station; leave out to choose", autocompletion=complete_name
    ),
]


@app.callback()
def instrument(ctx: typer.Context, json: Json = False, no_input: NoInput = False) -> None:
    """See the station's instruments, add one, and change or remove them.

    In a terminal, a menu lists the instruments with their status. Without one, or with --json, it prints the list."""
    alone(ctx, {"--json": json, "--no-input": no_input})
    if ctx.invoked_subcommand:
        return
    need_station()
    if json:
        with toolkit(json=True) as ui:
            ui.output([{"name": name, "problems": found} for name, found in counts(ui).items()])
        return
    if interactive(no_input):
        with toolkit(logo=True) as ui:
            instruments_menu(ui)
        return
    with toolkit() as ui:
        if not instrument_names():
            ui.print(
                f"No instruments in {cli.called(instruments_dir())}",
                mark="info",
                detail="Run vxl instrument add to add one",
            )
        for name, found in counts(ui).items():
            sys.stdout.write(f"{name}\t{status(found)}\n")


@app.command(
    cls=Command,
    epilog="""
        vxl instrument add  # Ask for the name and where to start from
        vxl instrument add demo --from vxl_spim/z-step  # Start from a template
        vxl instrument add bench-2 --from demo  # Start from a copy of your instrument
    """,
)
def add(
    name: Annotated[str | None, NAME.option()] = None,
    start: Annotated[str | None, FROM.option()] = None,
    no_input: NoInput = False,
) -> None:
    """Add an instrument, from a template or a copy of one you have.

    Asks for what NAME and --from do not give, shows what it will write, and asks before writing."""
    need_station()
    person = interactive(no_input)
    with toolkit(logo=person) as ui:
        add_instrument(ui, person, {"name": name, "from": start})


@app.command(
    cls=Command,
    epilog="""
        vxl instrument edit  # Ask which instrument and which file, then open your editor
        vxl instrument edit demo rig.yaml  # Change demo's rig.yaml
        EDITOR=nano vxl instrument edit demo default.yaml  # Use nano this time
    """,
)
def edit(
    name: Instrument = None,
    file: Annotated[str | None, FILE.option()] = None,
    no_input: NoInput = False,
) -> None:
    """Change 1 file of an instrument in your editor: rig.yaml or default.yaml.

    Asks which instrument and which file when NAME or FILE is left out. Checks the instrument when you close the
    editor, shows the changes, and asks before saving. A file with a problem that stops the instrument from opening is
    never saved: you edit it again, or keep the old file. The editor is $VISUAL, else $EDITOR, else vi."""
    need_station(name)
    person = interactive(no_input)
    with toolkit(logo=person) as ui:
        chosen = name or pick_instrument(ui, person)
        edit_instrument(ui, person, chosen, which_file(ui, person, FILE, file, FILES))


@app.command(
    cls=Command,
    epilog="""
        vxl instrument show  # Ask which instrument and which file, then show it
        vxl instrument show demo rig.yaml  # Show demo's rig.yaml
        vxl instrument show demo state.json > saved.json  # Copy the saved settings to a file
    """,
)
def show(
    name: Instrument = None,
    file: Annotated[str | None, SHOWN_FILE.option()] = None,
    no_input: NoInput = False,
) -> None:
    """Show 1 file of an instrument: rig.yaml, default.yaml or state.json.

    Asks which instrument and which file when NAME or FILE is left out. In a terminal: with colors, through a pager
    when taller than the screen. Otherwise the plain file. The station writes state.json at the operator's first
    save."""
    need_station(name)
    person = interactive(no_input)
    with toolkit(logo=person and (name is None or file is None)) as ui:
        chosen = name or pick_instrument(ui, person)
        shown = which_file(ui, person, SHOWN_FILE, file, shown_files(chosen))
    if not (instrument_folder(chosen) / shown).exists():
        raise CommandError(f"{chosen} has no {shown} yet.", "The station writes it at the first save.", code=1)
    show_file(chosen, shown)


@app.command(
    cls=Command,
    epilog="""
        vxl instrument remove  # Ask which instrument, then ask before deleting it
        vxl instrument remove demo --yes  # Delete demo's folder without asking
    """,
)
def remove(name: Instrument = None, yes: Yes = False, no_input: NoInput = False) -> None:
    """Remove an instrument: deletes its folder.

    Asks first. Without a person, give NAME and --yes."""
    need_station(name)
    person = interactive(no_input)
    with toolkit(logo=person and (name is None or not yes)) as ui:
        remove_instrument(ui, name or pick_instrument(ui, person), person, yes)


# === The menu: each choice runs the same code as its command ===


def instruments_menu(ui: RichToolkit) -> None:
    while True:
        rows = [(("one", name), name, status(found)) for name, found in counts(ui).items()]
        kind, name = menu(ui, "Instruments", rows, (("add", ""), "Add an instrument"))
        if kind == "exit":
            return
        if kind == "add":
            add_instrument(ui, True, {})
            ui.print_line()
            continue
        kind, file = jobs(ui, name, instrument_jobs(name))
        if kind == "show":
            show_file(name, file)
        elif kind == "edit":
            edit_instrument(ui, True, name, file)
            ui.print_line()
        elif kind == "devices":
            try_devices(ui, instrument_folder(name) / "rig.yaml", [], f"vxl devices {name}")
            ui.print_line()
        elif kind == "remove":
            remove_instrument(ui, name, True, False)
            ui.print_line()


def instrument_jobs(name: str) -> list[tuple[tuple[str, str], str, str]]:
    """1 rule: show every file, edit only the files a person writes. Voxel writes state.json (the operator's saved
    settings) at the first save in the station, so it can be shown, never edited here."""
    shows = [(("show", file), f"Show {file}", "") for file in shown_files(name)]
    note = {"default.yaml": "task defaults; saved settings are in state.json"} if STATE in shown_files(name) else {}
    edits = [(("edit", file), f"Edit {file}", note.get(file, "")) for file in FILES]
    devices = (("devices", ""), "Try devices", "open devices from rig.yaml in a Python shell")
    return [*shows, *edits, devices, (("remove", ""), "Remove", "")]


# === The jobs ===


def need_station(name: str | None = None) -> None:
    """The command stops when this computer runs no station, or when the instrument `name` is not there."""
    if not isinstance(computer.settings(), StationComputer):
        raise CommandError("This computer runs no station.", "Run vxl setup to add one")
    if name is not None and name not in instrument_names():
        raise CommandError(f"No instrument '{name}'", "Run vxl instrument to see them")


def pick_instrument(ui: RichToolkit, person: bool) -> str:
    """A person picks an instrument; the list filters as they type."""
    if not person:
        raise MissingFlagError("NAME")
    if not (names := instrument_names()):
        raise CommandError("No instruments yet.", "Run vxl instrument add to add one")
    return pick(ui, "Which instrument?", [(name, name, "") for name in names], names[0], typed="")


def shown_files(name: str) -> dict[str, str]:
    """The files of an instrument that can be shown: the 2 a person writes, and state.json once the station wrote it."""
    folder = instrument_folder(name)
    return {file: holds for file, holds in SHOWN.items() if file in FILES or (folder / file).exists()}


def status(found: int) -> str:
    return "valid" if not found else cli.count(found, "problem")


def counts(ui: RichToolkit) -> dict[str, int]:
    """Each instrument's number of problems. Reading instruments takes a moment, so a spinner shows."""
    if not instrument_names():
        return {}
    with ui.progress("Checking instruments…", transient=True):
        return {name: len(check_instrument(instrument_folder(name))[1]) for name in instrument_names()}


def source(text: str) -> tuple[dict[str, Any], str]:
    """What a new instrument starts from, and how to say it: a template, a copy of an instrument, or a YAML file.
    Raises ValueError when it is none of these."""
    if text in instrument_names():
        folder = instrument_folder(text)
        rig = YamlDocument.read(folder / "rig.yaml").data or {}
        rig.pop("id", None)
        rig.pop("name", None)
        default = (YamlDocument.read(folder / "default.yaml").data or {}) if (folder / "default.yaml").exists() else {}
        return {"rig": rig, "default": default}, f"a copy of {text}"
    try:
        return Templates.load(text), text
    except ValueError:
        raise ValueError(f"no template or instrument '{text}'") from None


def fit(ui: RichToolkit, hint: str, used: int) -> str:
    room = max(ui.console.width - used - 10, 20)
    return hint if len(hint) <= room else hint[: room - 1] + "…"


def add_instrument(ui: RichToolkit, person: bool, given: dict[str, Any]) -> None:
    with ui.progress("Loading templates…", transient=True):
        shipped = list(Templates.shipped())
    taken = instrument_names()
    if (start := given.get("from")) is not None:
        try:
            source(start)
        except ValueError as error:
            raise bad(FROM.flag, str(error), f"Templates: {', '.join(shipped)}") from None
    if not person and (given.get("name") is None or start is None):
        raise MissingFlagError(NAME.flag if given.get("name") is None else FROM.flag)
    width = max(map(len, [*shipped, *taken]), default=10)
    options = [(t, t, fit(ui, Templates.describe(t), width)) for t in shipped]
    options += [(n, n, "copy of your instrument") for n in taken]
    first = "vxl_spim/z-step" if "vxl_spim/z-step" in shipped else options[0][0]

    def ask(form: Form) -> tuple[Path, tuple[str, dict[str, Any], str]]:
        chosen = form.text(NAME, kind=cli.fresh(Ident, taken))
        start_from = start or form.choose("from", FROM.label, options, first)
        template, label = source(start_from)
        rows = grid(GRAY, "")
        for file in FILES:
            rows.add_row(file, f"from {label}")
        cli.indented(ui, rows, left=4)
        ui.print_line()
        return instrument_folder(chosen), (chosen, template, label)

    if (done := review(ui, person, given, {}, ask)) is None:
        return
    chosen, template, label = done[1]
    try:
        with ui.progress(f"Writing {chosen}.voxel…", transient=True):
            found = create_instrument(template, chosen)
    except ValueError as error:
        raise CommandError(str(error)) from None
    ui.print(f"New instrument: {chosen}, from {label}", mark="done")
    for problem in found:
        ui.print(problem.msg, mark="warn")


def show_file(name: str, file: str) -> None:
    path = instrument_folder(name) / file
    cli.page([(path, "", path.read_text())])


def which_file(ui: RichToolkit, person: bool, question: Question, given: str | None, offered: dict[str, str]) -> str:
    """The file a command names, checked; else a person picks from `offered`."""
    if given is not None:
        return Form(ui, person, {"file": given}).text(question)
    if not person:
        raise MissingFlagError(question.flag)
    return pick(ui, question.label, [(file, file, holds) for file, holds in offered.items()], "rig.yaml")


def edit_instrument(ui: RichToolkit, person: bool, name: str, file: str) -> None:
    """Edits 1 file; the check reads the whole instrument, with the other file as it is."""
    folder = instrument_folder(name)
    before = (folder / file).read_text() if (folder / file).exists() else ""

    def check(root: Path, _texts: dict[str, str]) -> bool:
        for other in FILES:
            if other != file and (folder / other).exists():
                shutil.copy(folder / other, root / other)
        with ui.progress(f"Checking {folder.name}…", transient=True):
            ok, found = check_instrument(root)
        if not ok:
            cli.problems(ui, "The edit", found)
        return ok

    def show_changes(texts: dict[str, str]) -> None:
        ui.print(cli.path_text(folder / file))
        cli.diff(ui, before, texts[file], context=2)
        ui.print_line()

    if (result := cli.edit(ui, person, {file: before}, folder.name, check, show_changes, folder / file)) is None:
        return
    atomic_write(folder / file, result[file])
    ui.print(f"Saved {cli.called(folder / file)}", mark="done")
    for problem in check_instrument(folder)[1]:
        ui.print(problem.msg, mark="warn")


def remove_instrument(ui: RichToolkit, name: str, person: bool, yes: bool) -> None:
    folder = instrument_folder(name)
    if not yes and not person:
        raise MissingFlagError("--yes")
    if not yes and not confirm(ui, f"Remove {name}?", False, f"deletes {cli.called(folder)}"):
        ui.print("Nothing removed.", mark="info")
        return
    shutil.rmtree(folder)
    ui.print(f"Removed {name}", mark="done")
