"""`vxl setup`: set up this computer, or change it.

Every run asks every question. On a computer with voxel.yaml, its answers are the defaults, so Enter keeps them. Then
it shows the changes and asks before writing. Each question has a flag, for scripts."""

from collections.abc import Collection
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

import typer
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text
from rich_toolkit import RichToolkit
from ruamel.yaml import YAML

from vxl._utils.files import atomic_write
from vxl.settings import VoxelSettings, voxel_home

from . import checks, files
from .checks import ComputerId, Ident
from .files import HOST, Part, part_of
from .kit import answers, display, editor
from .kit.answers import Folder, Name
from .kit.ask import (
    CommandError,
    Form,
    MissingFlagError,
    NoInput,
    Question,
    alone,
    bad,
    checked,
    flag_of,
    interactive,
    pairs,
    review,
)
from .kit.style import GRAY, Command, Group, toolkit

app = typer.Typer(
    cls=Group,
    invoke_without_command=True,
    epilog="""
        vxl setup  # Ask every question; Enter keeps what voxel.yaml has
        vxl setup --station --lab  # Set up a station and a lab
        vxl setup --no-input --station-name rig-5  # Change 1 answer; ask nothing
    """,
)

P_PARTS, P_COMPUTER, P_STATION, P_LAB, P_NODES = "Parts", "This computer", "Station", "Lab", "Nodes"

# Every question with a flag, written once: its prompt, its flag, its help line and its answer type.
STATION = Question("station", "Station", "Set up a station, or not", panel=P_PARTS, shape="switch")
LAB = Question("lab", "Lab", "Set up a lab next to the station, or not", panel=P_PARTS, shape="switch")
NODES = Question("nodes", "Station nodes", "Set up nodes, or not", panel=P_PARTS, shape="switch")
COMPUTER_ID = Question(
    "id",
    "Computer id",
    "The id from an old voxel.yaml; leave out for a new id",
    ComputerId,
    P_COMPUTER,
    "<UUID>",
    placeholder="new",
)
MACHINE_STORE = Question(
    "machine_store", "Store folder, for images", "Store folder, for images", Folder, P_COMPUTER, "<DIR>"
)
MACHINE_SCRATCH = Question(
    "machine_scratch",
    "Scratch folder, for staged uploads",
    "Scratch folder, for staged uploads",
    Folder,
    P_COMPUTER,
    "<DIR>",
)
STATION_NAME = Question("station_name", "Station name", "Station name", Name, P_STATION, "<NAME>")
LAB_NAME = Question("lab_name", "Lab name", "Lab name", Name, P_LAB, "<NAME>")
NODE_ADDRESS = Question(
    "node_address",
    "Node",
    "Add a node, or change the one with this id",
    panel=P_NODES,
    metavar="<ID=ADDRESS>",
    shape="many",
)

PARTS = {  # in menu order
    Part.STATION: ("Station", "runs instruments"),
    Part.NODES: ("Station nodes", "runs devices for a station"),
}
FITS = {  # the main parts each flag fits
    "id": set(Part),
    "machine_store": set(Part),
    "machine_scratch": set(Part),
    "station": {Part.STATION},
    "station_name": {Part.STATION},
    "lab": {Part.STATION},
    "lab_name": {Part.STATION},
    "nodes": {Part.NODES},
    "node_address": {Part.NODES},
}
IMPLIES = {  # flags that answer Yes to "set up this part?"; the lab is part of a station
    Part.STATION: ("station_name", "lab", "lab_name"),
    Part.NODES: ("node_address",),
}
ALONE = "station nodes stand alone: they cannot share a computer with a station"
RESTART = "Delete voxel.yaml, then run vxl setup to set up something else"
RIG_NOTE = "Its name in the instrument's rig.yaml"
LOW_SPACE = 100e9  # my judgment: a store under 100 GB fills in a few runs


@app.callback()
def setup(
    ctx: typer.Context,
    station: Annotated[bool | None, STATION.option()] = None,
    lab: Annotated[bool | None, LAB.option()] = None,
    nodes: Annotated[bool | None, NODES.option()] = None,
    computer_id: Annotated[str | None, COMPUTER_ID.option()] = None,
    machine_store: Annotated[str | None, MACHINE_STORE.option()] = None,
    machine_scratch: Annotated[str | None, MACHINE_SCRATCH.option()] = None,
    station_name: Annotated[str | None, STATION_NAME.option()] = None,
    lab_name: Annotated[str | None, LAB_NAME.option()] = None,
    node_address: Annotated[list[str] | None, NODE_ADDRESS.option()] = None,
    no_input: NoInput = False,
) -> None:
    """Set up this computer, or change it.

    Asks every question. On a computer that has voxel.yaml, its answers are the defaults, so Enter keeps them. Shows
    the changes and asks before writing. Each question has a flag, for scripts."""
    given = {  # by question key; a list flag that is not given is None, like the others
        "station": station,
        "lab": lab,
        "nodes": nodes,
        "id": computer_id,
        "machine_store": machine_store,
        "machine_scratch": machine_scratch,
        "station_name": station_name,
        "lab_name": lab_name,
        "node_address": list(node_address or []) or None,
    }
    alone(ctx, {flag_of(key): value for key, value in given.items()} | {"--no-input": no_input})
    if ctx.invoked_subcommand:
        return
    person = interactive(no_input)
    with toolkit(logo=person) as ui:
        run(ui, person, given)


@app.command(
    cls=Command,
    epilog="""
        vxl setup edit  # Change voxel.yaml in your editor
        EDITOR=nano vxl setup edit  # Use nano this time
    """,
)
def edit(no_input: NoInput = False) -> None:
    """Change voxel.yaml in your editor.

    Checks the file when you close the editor, shows the changes, and asks before saving. A file with a problem is
    never saved: you edit it again, or keep the old file. The editor is $VISUAL, else $EDITOR, else vi."""
    files.read_file()
    person = interactive(no_input)
    with toolkit(logo=person) as ui:
        edit_file(ui, person)


def edit_file(ui: RichToolkit, person: bool) -> None:
    """`vxl setup edit`, once voxel.yaml reads well."""
    path = VoxelSettings.path()
    old = path.read_text()

    def show_changes(texts: dict[str, str]) -> None:
        display.diff(ui, old, texts["voxel.yaml"])
        ui.print_line()

    def check(_root: Path, texts: dict[str, str]) -> bool:
        return files.read_text(ui, texts["voxel.yaml"], "The edit") is not None

    if (result := editor.edit(ui, person, {"voxel.yaml": old}, "", check, show_changes, path)) is None:
        return
    atomic_write(path, result["voxel.yaml"])
    ui.print(f"Saved {display.called(path)}", mark="done")
    if nodes := VoxelSettings.from_text(result["voxel.yaml"]).nodes:
        ui.print_line()
        warn_hosts(ui, [entry.address for entry in nodes.values()])


# === 1 run: the questions, the changes, Write? ===


def run(ui: RichToolkit, person: bool, given: dict[str, Any]) -> None:
    have = read_settings()
    node_flags = pairs(given.get("node_address"), NODE_ADDRESS.flag, "ID=ADDRESS")
    old = VoxelSettings.path().read_text() if have else ""
    base = from_file(have) if have else {}  # the file's answers: the first defaults
    made_id = str(uuid4())  # a new computer's id, the same on every pass

    def ask(form: Form) -> tuple[Path, str] | None:
        questions(form, have, node_flags)
        new = files.document(form.answers, old, made_id)
        if new == old:
            ui.print("No changes.", mark="info")
            return None
        preview(form, old, new, base)
        return VoxelSettings.path(), new

    if (done := review(ui, person, given, base, ask)) is None:
        return
    form, new = done
    steps = write(ui, form.answers, new, base)
    ui.print_line()
    display.next_lines(ui, steps | {"vxl start": "start what voxel.yaml says"})


def read_settings() -> VoxelSettings | None:
    """voxel.yaml; None when there is no file yet."""
    if not VoxelSettings.path().exists():
        return None
    settings = files.read_file()
    if part_of(settings) is None:
        raise CommandError(f"{display.called(VoxelSettings.path())} runs nothing", "Run vxl setup edit to change it")
    return settings


def from_file(settings: VoxelSettings) -> dict[str, Any]:
    """The file's answers, by the keys of the questions: the defaults of the next run."""
    machine = (YAML(typ="safe").load(VoxelSettings.path().read_text()) or {}).get("machine") or {}

    def written(key: str, value: Path) -> str:
        """A folder as the file writes it, such as ~/voxel/store; the default folder when the file gives none."""
        return str(machine.get(key) or display.short(value))

    return {
        "part": part_of(settings),
        "id": str(settings.id),
        "machine_store": written("store", settings.machine.store),
        "machine_scratch": written("scratch", settings.machine.scratch),
        "station_name": settings.station.name if settings.station else None,
        "lab": settings.lab is not None,
        "lab_name": settings.lab.name if settings.lab else None,
        "nodes": {node: entry.address for node, entry in settings.nodes.items()} if settings.nodes else None,
    }


# === The questions, in order ===


def questions(form: Form, have: VoxelSettings | None, node_flags: list[tuple[str, str]]) -> None:
    main = part(form, have)
    if main == Part.NODES and not node_flags and not form.defaults.get("nodes") and form.person:
        need_network()  # before any question: without a network there is nothing to set up
    form.text(COMPUTER_ID, default="")
    if main == Part.STATION:
        station(form)
        lab(form)
    else:
        form.answers["lab"] = False
        machine(form)
        ask_nodes(form, node_flags)


def part(form: Form, have: VoxelSettings | None) -> Part:
    """What the computer runs. A first run asks it, or flags answer it. On a computer with voxel.yaml it is set: no
    question, and flags change answers, never what the computer runs."""
    given = form.given
    wanted = {part: wants(given, part) for part in Part}
    if wanted[Part.NODES] and wanted[Part.STATION]:
        raise bad("--nodes" if given.get("nodes") else "--node-address", ALONE)
    options = [(part, label, hint) for part, (label, hint) in PARTS.items() if wanted[part] is not False]
    if not options:
        raise bad("--no-nodes", "nothing is left to set up")
    values = [value for value, _, _ in options]
    flagged = [part for part in Part if wanted[part]]
    if (current := part_of(have) if have else None) is not None:  # read_settings refuses a file that runs nothing
        if current not in values:
            raise bad(f"--no-{current}", "nothing is left to set up", RESTART)
        main = current
    elif flagged:
        main = flagged[0]
    else:
        main = form.choose("part", "What do you want to set up?", options, values[0])
    form.answers["part"] = main
    for key, fits in FITS.items():  # every flag given must fit what the computer runs
        if given.get(key) not in (None, False) and main not in fits:
            raise bad(flag_of(key), ALONE)
    return main


def wants(given: dict[str, Any], part: Part) -> bool | None:
    """The flags' answer to "set up this part?": True, False, or None (not given)."""
    switch = given.get(part.value)
    implied = [key for key in IMPLIES[part] if given.get(key) not in (None, False)]  # --no-lab implies nothing
    if switch is False and implied:
        raise bad(flag_of(implied[0]), f"it does not fit --no-{part}")
    return True if implied else switch


def station(form: Form) -> None:
    form.text(STATION_NAME, HOST)
    machine(form)


def machine(form: Form) -> None:
    form.text(MACHINE_STORE, display.short(voxel_home() / "store"))
    form.text(MACHINE_SCRATCH, display.short(voxel_home() / "scratch"))


def lab(form: Form) -> None:
    """The lab's settings, next to the station: its task forms and stores."""
    flag = form.given.get("lab")
    if flag is False and form.given.get("lab_name") is not None:
        raise bad(LAB_NAME.flag, "it does not fit --no-lab")
    want = True if form.given.get("lab_name") is not None else flag
    if want is None:
        want = form.yes("lab", "Set up a lab on this computer?", False)
    form.answers["lab"] = want
    if want:
        form.text(LAB_NAME, f"{form.answers['station_name']} lab")


def ask_nodes(form: Form, node_flags: list[tuple[str, str]]) -> None:
    """The nodes here now, each kept or not and then its id and port; the nodes the flags give; then new nodes."""
    flag = NODE_ADDRESS.flag
    before = list((form.defaults.get("nodes") or {}).items())
    found: dict[str, str] = {}
    for index, (name, address) in enumerate(before):
        if not form.person:
            found[name] = address
            continue
        if not form.yes(f"keep {name}", f"Keep {name}?", True):
            continue
        others = found | dict(before[index + 1 :])
        node = form.input("Node id", name, answers.fresh(Ident, others), flag, note=RIG_NOTE)
        port = str(checks.port_of(address))
        found[node] = form.input("Port", port, checks.node_port(checks.ip_of(address), others), flag)
    for name, address in node_flags:  # a flag adds a node, or changes the one with its id
        found.pop(name, None)
        found[checked(flag, answers.fresh(Ident, found), name)] = checked(flag, checks.node_address(found), address)
    warn_hosts(form.ui, [address for _, address in node_flags])
    if not found and not form.person:
        raise MissingFlagError(f"{flag} ID=ADDRESS: a node computer needs at least 1 node")
    known = [*found.values(), *(address for _, address in before)]
    ip, port = (checks.ip_of(known[0]) if known else None), 5555  # every node here talks to the same station
    while not found or form.yes("another", "Add another node?", False):
        if ip is None:
            ip = network(form)
        while not checks.port_free(port) or checks.port_user(port, found):
            port += 1
        node = form.input("Node id", None, answers.fresh(Ident, found), flag, note=RIG_NOTE)
        found[node] = form.input("Port", str(port), checks.node_port(ip, found), flag)
    form.answers["nodes"] = found


def need_network() -> dict[str, str]:
    """This computer's addresses; stops setup when it has none."""
    if found := checks.addresses():
        return found
    hint = "Connect it to the station's network, then run vxl setup to set up nodes"
    raise CommandError("This computer has no network address now.", hint, code=1)


def network(form: Form) -> str:
    """The address the station reaches this computer at. A question only when there is a choice."""
    found = need_network()
    if len(found) == 1:
        return next(iter(found))
    main = checks.local_ip()
    options = [(ip, ip, card) for ip, card in found.items()]
    return form.choose(
        "network", "Station network", options, main if main in found else next(iter(found)), columns=True
    )


# === The file: the changes, and writing it ===


def preview(form: Form, old: str, new: str, base: dict[str, Any]) -> None:
    """The file as it will be. On a file that exists: changed lines get a green + or a red -."""
    ui, a = form.ui, form.answers
    if old:
        display.diff(ui, old, new)
    else:
        display.yaml(ui, new)  # a first run: every line is new
    ui.print_line()
    notes = 0
    for folder in dict.fromkeys((a["machine_store"], a["machine_scratch"])) if "machine_store" in a else []:
        if folder in (base.get("machine_store"), base.get("machine_scratch")):
            continue
        if checks.missing(folder):
            ui.print(f"New folder: {folder}", mark="info")
            notes += 1
        if checks.free_bytes(folder) < LOW_SPACE:
            ui.print(f"{folder} has only {checks.free(folder)}", mark="warn")
            notes += 1
    if notes:
        ui.print_line()


def write(ui: RichToolkit, a: dict[str, Any], new: str, base: dict[str, Any]) -> dict[str, str]:
    """Writes the file and makes new folders; returns the Next: lines."""
    VoxelSettings.from_text(new)  # the questions' checks make a good file; this is the last guard
    path = VoxelSettings.path()
    voxel_home().mkdir(parents=True, exist_ok=True)
    atomic_write(path, new)
    ui.print(f"{'Saved' if base else 'Wrote'} {display.called(path)}", mark="done")
    for folder in dict.fromkeys((a["machine_store"], a["machine_scratch"])) if "machine_store" in a else []:
        folder_path = Path(folder).expanduser()
        if not folder_path.exists():
            folder_path.mkdir(parents=True)
            ui.print(f"Made {folder}", mark="done")
    if a["part"] == Part.NODES:
        ui.print_line()
        rig_lines(ui, a["nodes"])
    steps = {}
    if a.get("station_name") and not base.get("station_name"):
        steps["vxl instrument add"] = "add an instrument"
    if a["lab"] and not base.get("lab"):
        steps["vxl setup edit"] = "add your task forms and stores"
    return steps


def warn_hosts(ui: RichToolkit, addresses: Collection[str]) -> None:
    """A warning for each node host this computer does not have now, like a port in use."""
    for host in dict.fromkeys(host for address in addresses if (host := checks.host_missing(address))):
        ui.print(
            f"{host} is not an address of this computer now.",
            mark="warn",
            detail="A node cannot start there until it is.",
        )
        ui.print_line()


def rig_lines(ui: RichToolkit, nodes: dict[str, str]) -> None:
    """The nodes as the instrument's rig.yaml must name them."""
    rig = "nodes:\n" + "".join(f"  {n}:\n    address: {addr}\n" for n, addr in nodes.items())
    ui.print(Text("  Put the same addresses in the instrument's rig.yaml:"))
    body = Syntax(rig.rstrip(), "yaml", theme=display.YAML_THEME, background_color="default")
    display.indented(ui, Panel(body, title="rig.yaml", title_align="left", border_style=GRAY, expand=False))
