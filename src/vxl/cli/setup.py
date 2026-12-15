"""`vxl setup`: set up this computer, or change it.

Every run asks every question. On a computer with voxel.yaml, its answers are the defaults, so Enter keeps them. Then
it shows the changes and asks before writing. Each question has a flag, for scripts."""

import http.client
import json
import socket
from collections.abc import Collection
from http import HTTPStatus
from importlib.metadata import version
from ipaddress import IPv4Address
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text
from rich_toolkit import RichToolkit
from ruamel.yaml import YAML
from vxl_core.files import atomic_write
from vxl_core.machine import voxel_home
from vxlib.cli import (
    GRAY,
    Command,
    CommandError,
    Folder,
    Form,
    Group,
    JoinCode,
    MissingFlagError,
    Name,
    NoInput,
    Question,
    alone,
    bad,
    checked,
    flag_of,
    interactive,
    pairs,
    review,
    toolkit,
)
from vxlib.schema import new_id

from vxl.cli import computer
from vxl.cli.computer import ComputerId, Ident
from vxl.lab import lab_folder
from vxl.settings import ComputerRole, LabSettings, VoxelSettings, instruments_dir
from vxl.web.uplink import JoinRequest, JoinResponse, join_path
from vxlib import cli

app = typer.Typer(
    add_completion=False,  # vxl itself has the completion options
    cls=Group,
    invoke_without_command=True,
    epilog="""
        vxl setup  # Ask every question; Enter keeps what voxel.yaml has
        vxl setup --station --lab  # Set up a station and a lab
        vxl setup --lab --no-station  # Set up a lab alone, for stations on other computers
        vxl setup --join lab-host:8080/K7QF-2M9X  # Join the lab on another computer
        vxl setup --no-input --station-name rig-5  # Change 1 answer; ask nothing
    """,
)

HOST = socket.gethostname().split(".")[0]  # this computer's name: the first station name to offer
P_ROLES, P_COMPUTER, P_STATION, P_LAB, P_NODES = "Roles", "This computer", "Station", "Lab", "Nodes"

# Every question with a flag, written once: its prompt, its flag, its help line and its answer type.
STATION = Question("station", "Station", "Set up a station, or not", panel=P_ROLES, shape="switch")
LAB = Question("lab", "Lab", "Set up a lab, or not", panel=P_ROLES, shape="switch")
NODES = Question("nodes", "Nodes", "Set up nodes, or not", panel=P_ROLES, shape="switch")
COMPUTER_ID = Question(
    "id",
    "Computer id",
    "The id from an old voxel.yaml; leave out for a new id",
    ComputerId,
    P_COMPUTER,
    "<ID>",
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
NETWORK = Question(
    "network",
    "Open this computer to the lab network?",
    "Let other computers reach this computer's server: windows, and the stations of its lab",
    panel=P_COMPUTER,
    shape="switch",
)
JOIN = Question(
    "join", "Join code", "Join a lab on another computer with a code from vxl lab invite", JoinCode, P_LAB, "<CODE>"
)
NODE_ADDRESS = Question(
    "node_address",
    "Node",
    "Add a node, or change the one with this id",
    panel=P_NODES,
    metavar="<ID=ADDRESS>",
    shape="many",
)

ROLES = [  # the boxes of the first question, in order: (role, name, hint); nodes run alone, under an "or" line
    (ComputerRole.STATION, "Station", "runs instruments"),
    (ComputerRole.LAB, "Lab", "keeps the lab's records"),
    (ComputerRole.NODES, "Nodes", "run devices for a station"),
]
FIRST_ROLES = frozenset({ComputerRole.STATION, ComputerRole.LAB})  # the boxes checked on a first run
IMPLIES = {  # flags that answer role boxes: each box the flag checks (True) or unchecks (False)
    "station_name": {ComputerRole.STATION: True},
    "lab_name": {ComputerRole.LAB: True},
    "join": {ComputerRole.STATION: True, ComputerRole.LAB: False},  # a station that joins a lab runs none here
    "node_address": {ComputerRole.NODES: True},
}
FITS = {  # flags that fit only some roles
    "machine_store": {ComputerRole.STATION, ComputerRole.NODES},  # a lab alone writes no images
    "machine_scratch": {ComputerRole.STATION, ComputerRole.NODES},
    "network": {ComputerRole.STATION, ComputerRole.LAB},  # a node computer runs no server
}
ALONE = "nodes stand alone: they cannot share a computer with a station or a lab"
LAB_ENV_NAME = "VOXEL_STATION_TOKEN"  # in .env: the station's token for its lab
RIG_NOTE = "Its name in the instrument's rig.yaml"
JOIN_TIMEOUT_S = 15.0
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
    network: Annotated[bool | None, NETWORK.option()] = None,
    join: Annotated[str | None, JOIN.option()] = None,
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
        "network": network,
        "join": join,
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
    computer.settings()
    person = interactive(no_input)
    with toolkit(logo=person) as ui:
        edit_file(ui, person)


def edit_file(ui: RichToolkit, person: bool) -> None:
    """`vxl setup edit`, once voxel.yaml reads well."""
    path = VoxelSettings.path()
    old = path.read_text()

    def show_changes(texts: dict[str, str]) -> None:
        cli.diff(ui, old, texts["voxel.yaml"])
        ui.print_line()

    def check(_root: Path, texts: dict[str, str]) -> bool:
        return computer.check_settings(ui, texts["voxel.yaml"], "The edit") is not None

    if (result := cli.edit(ui, person, {"voxel.yaml": old}, "", check, show_changes, path)) is None:
        return
    atomic_write(path, result["voxel.yaml"])
    ui.print(f"Saved {cli.called(path)}", mark="done")
    if nodes := VoxelSettings.from_text(result["voxel.yaml"]).nodes:
        ui.print_line()
        warn_hosts(ui, [entry.address for entry in nodes.values()])


# === 1 run: the questions, the changes, Write? ===


def run(ui: RichToolkit, person: bool, given: dict[str, Any]) -> None:
    have = read_settings()
    node_flags = pairs(given.get("node_address"), NODE_ADDRESS.flag, "ID=ADDRESS")
    old = VoxelSettings.path().read_text() if have else ""
    base = from_file(have) if have else {}  # the file's answers: the first defaults
    made_id = new_id()  # a new computer's id, the same on every pass

    def ask(form: Form) -> tuple[Path, str] | None:
        questions(form, node_flags)
        new = document(form.answers, old, made_id, base)
        if new == old:
            ui.print("No changes.", mark="info")
            return None
        preview(form, old, new, base)
        return VoxelSettings.path(), new

    if (done := review(ui, person, given, base, ask)) is None:
        return
    form, new = done
    if code := form.answers.get(JOIN.key):  # only after Write?, so a No or Ctrl+C leaves the code unused
        station_id = form.answers["id"] or made_id
        form.answers["lab_token"] = join_lab(ui, code, station_id, form.answers["station_name"])
    steps = write(ui, form.answers, new, base)
    ui.print_line()
    cli.next_lines(ui, steps | {"vxl start": "start what voxel.yaml says"})


def read_settings() -> VoxelSettings | None:
    """voxel.yaml; None when there is no file yet."""
    if not VoxelSettings.path().exists():
        return None
    settings = computer.settings()
    if not settings.roles:
        raise CommandError(f"{cli.called(VoxelSettings.path())} runs nothing", "Run vxl setup edit to change it")
    return settings


def from_file(settings: VoxelSettings) -> dict[str, Any]:
    """The file's answers, by the keys of the questions: the defaults of the next run."""
    machine = (YAML(typ="safe").load(VoxelSettings.path().read_text()) or {}).get("machine") or {}

    def written(key: str, value: Path) -> str:
        """A folder as the file writes it, such as ~/voxel/store; the default folder when the file gives none."""
        return str(machine.get(key) or cli.short(value))

    return {
        "roles": settings.roles,
        "id": settings.id,
        "machine_store": written("store", settings.machine.store),
        "machine_scratch": written("scratch", settings.machine.scratch),
        "station_name": settings.station.name if settings.station else None,
        "lab_name": settings.lab.name if isinstance(settings.lab, LabSettings) else None,
        "network": settings.server.on_network,
        "lab_link": settings.lab if isinstance(settings.lab, str) else None,
        "nodes": {node: entry.address for node, entry in settings.nodes.items()} if settings.nodes else None,
    }


# === The questions, in order ===


def questions(
    form: Form,
    node_flags: list[tuple[str, str]],
) -> None:
    roles = ask_roles(form)
    if roles == {ComputerRole.NODES} and not node_flags and not form.defaults.get("nodes") and form.person:
        need_network()  # before any question: without a network there is nothing to set up
    form.text(COMPUTER_ID, default="")
    if ComputerRole.STATION in roles:
        form.text(STATION_NAME, HOST)
    if roles & FITS["machine_store"]:
        machine(form)
    if ComputerRole.LAB in roles:
        form.text(LAB_NAME, f"{form.answers.get('station_name') or HOST} lab")
    elif ComputerRole.STATION in roles:
        join_or_stay(form)
    if ComputerRole.NODES in roles:
        ask_nodes(form, node_flags)
    else:
        lab_network(form, roles)


def ask_roles(form: Form) -> frozenset[ComputerRole]:
    """What this computer runs: boxes, checked as voxel.yaml has them (Station and Lab on a first run). Flags answer
    them the way the boxes do: checking a role unchecks the roles it cannot share with."""
    given = form.given
    said = {role: wants(given, role) for role in ComputerRole}
    if all(answer is None for answer in said.values()):
        roles = form.choose_many(
            "roles", "What does this computer run?", ROLES, form.default("roles", FIRST_ROLES), ComputerRole.NODES
        )
    else:
        on = {role for role, answer in said.items() if answer}
        off = {role for role, answer in said.items() if answer is False}
        if ComputerRole.NODES in on and on != {ComputerRole.NODES}:
            raise bad("--nodes" if given.get("nodes") else "--node-address", ALONE)
        picked = set(form.default("roles", FIRST_ROLES))
        if ComputerRole.NODES in on:
            picked = {ComputerRole.NODES}
        elif on:
            picked = (picked - {ComputerRole.NODES}) | on
        picked -= off
        if not picked:
            raise bad(f"--no-{min(off)}", "nothing is left to set up")
        roles = form.answers["roles"] = frozenset(picked)
    for key, fits in FITS.items():  # every flag given must fit what the computer runs
        if given.get(key) not in (None, False) and not roles & fits:
            raise bad(flag_of(key), "it needs " + " or ".join(flag_of(role) for role in ComputerRole if role in fits))
    return roles


def wants(given: dict[str, Any], role: ComputerRole) -> bool | None:
    """The flags' answer to "run this role?": True, False, or None when no flag says. Flags that disagree stop setup."""
    said = [] if (switch := given.get(role.value)) is None else [(flag_of(role) if switch else f"--no-{role}", switch)]
    said += [(flag_of(key), boxes[role]) for key, boxes in IMPLIES.items() if role in boxes and given.get(key)]
    for flag, answer in said[1:]:
        if answer != said[0][1]:
            raise bad(flag, f"it does not fit {said[0][0]}")
    return said[0][1] if said else None


def machine(form: Form) -> None:
    form.text(MACHINE_STORE, cli.short(voxel_home() / "store"))
    form.text(MACHINE_SCRATCH, cli.short(voxel_home() / "scratch"))


def join_or_stay(form: Form) -> None:
    """A station with no lab here joins the lab on another computer, with a code from `vxl lab invite`, or stays in
    the lab it joined. The code is used after Write? (in :func:`run`); until then the lab's address is only an answer.
    So after No, the next pass asks for the code again, and offers no lab to stay in that the station never joined."""
    address = form.defaults.get("lab_link")
    if form.flag(JOIN) is None and address and not form.defaults.get(JOIN.key):
        options = [
            ("stay", f"Stay in the lab at {address}", ""),
            ("join", "Join another lab", "with a code from vxl lab invite"),
        ]
        if form.choose("lab_choice", "The station's lab", options, "stay") == "stay":
            form.answers["lab_link"], form.answers["lab_token"] = address, form.defaults.get("lab_token")
            return
    form.answers["lab_link"] = lab_address(form.text(JOIN))


def lab_address(code: str) -> str:
    """The address of the lab that a join code names: the code without its secret."""
    return f"http://{code.rpartition('/')[0]}"


def lab_network(form: Form, roles: frozenset[ComputerRole]) -> None:
    """Whether other computers reach this computer's server. A lab alone is always open to the lab network, so the
    stations of other computers can reach it."""
    given = form.given.get("network")
    if roles != {ComputerRole.LAB}:
        default = bool(form.defaults.get("network"))
        form.answers["network"] = given if given is not None else form.yes("network", NETWORK.label, default)
        return
    if given is False:
        raise bad("--no-network", "a lab without a station must be open to the lab network")
    if not form.defaults.get("network"):
        form.ui.print("The lab is open to the lab network, so stations can reach it.", mark="info")
    form.answers["network"] = True


def join_lab(ui: RichToolkit, code: str, station_id: str, name: str) -> str:
    """Join the lab that ``code`` names, with 1 HTTP request: the station's token. Stops, before anything is written,
    when no lab answers there or the lab refuses."""
    where, _, secret = code.rpartition("/")
    address = lab_address(code)
    asked = JoinRequest(code=secret, name=name, host=socket.gethostname(), version=version("vxl"))
    with ui.progress(f"Joining the lab at {address}", transient=True):
        connection = http.client.HTTPConnection(where, timeout=JOIN_TIMEOUT_S)
        try:
            connection.request(
                "POST", join_path(station_id), asked.model_dump_json(), {"Content-Type": "application/json"}
            )
            answer = connection.getresponse()
            status, body = answer.status, answer.read()
        except (OSError, http.client.HTTPException) as error:
            hint = "Check the address, and that vxl start runs on the lab's computer"
            raise CommandError(f"No lab answers at {address}", hint, code=1) from error
        finally:
            connection.close()
    if status != HTTPStatus.OK:
        try:
            detail = json.loads(body)["detail"]
        except (ValueError, KeyError, TypeError):
            detail = f"it answered {status}; is {address} a Voxel lab?"
        raise CommandError(f"The lab refused to join: {detail}", None, code=1)
    joined = JoinResponse.model_validate_json(body)
    ui.print(f"Joined the lab {joined.lab_name}", mark="done")
    return joined.token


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
        node = form.input("Node id", name, cli.fresh(Ident, others), flag, note=RIG_NOTE)
        port = str(computer.port_of(address))
        found[node] = form.input("Port", port, computer.node_port(computer.ip_of(address), others), flag)
    for name, address in node_flags:  # a flag adds a node, or changes the one with its id
        found.pop(name, None)
        found[checked(flag, cli.fresh(Ident, found), name)] = checked(flag, computer.node_address(found), address)
    warn_hosts(form.ui, [address for _, address in node_flags])
    if not found and not form.person:
        raise MissingFlagError(f"{flag} ID=ADDRESS: a node computer needs at least 1 node")
    known = [*found.values(), *(address for _, address in before)]
    ip, port = (computer.ip_of(known[0]) if known else None), 5555  # every node here talks to the same station
    while not found or form.yes("another", "Add another node?", False):
        if ip is None:
            ip = network(form)
        while not computer.port_free(port) or computer.port_user(port, found):
            port += 1
        node = form.input("Node id", None, cli.fresh(Ident, found), flag, note=RIG_NOTE)
        found[node] = form.input("Port", str(port), computer.node_port(ip, found), flag)
    form.answers["nodes"] = found


def need_network() -> dict[str, str]:
    """This computer's addresses; stops setup when it has none."""
    if found := computer.addresses():
        return found
    hint = "Connect it to the station's network, then run vxl setup to set up nodes"
    raise CommandError("This computer has no network address now.", hint, code=1)


def network(form: Form) -> str:
    """The address the station reaches this computer at. A question only when there is a choice."""
    found = need_network()
    if len(found) == 1:
        return next(iter(found))
    main = computer.local_ip()
    options = [(ip, ip, card) for ip, card in found.items()]
    return form.choose(
        "network", "Station network", options, main if main in found else next(iter(found)), columns=True
    )


# === The file: the changes, and writing it ===


def document(a: dict[str, Any], old: str, made_id: str, base: dict[str, Any]) -> str:
    """voxel.yaml with the answers. It starts from the file as it is, so comments and other settings stay."""
    roles: frozenset[ComputerRole] = a["roles"]
    nodes: dict[str, str] = a.get("nodes") or {}
    alone = ComputerRole.NODES in roles
    sections: dict[str, Any] = {
        "schema_version": 1,
        "id": a["id"] or made_id,
        "lab": {"name": a["lab_name"]} if ComputerRole.LAB in roles else a.get("lab_link"),
        "station": {"name": a["station_name"]} if ComputerRole.STATION in roles else None,
        "server": None if alone else {"host": str(IPv4Address(0)) if a["network"] else None},  # 0.0.0.0: the network
        "nodes": None,
    }
    if "machine_store" in a:
        sections["machine"] = {"store": a["machine_store"], "scratch": a["machine_scratch"]}
    if alone:
        gone = {node: None for node in base.get("nodes") or {} if node not in nodes}
        sections["nodes"] = gone | {node: {"address": address} for node, address in nodes.items()}
    return VoxelSettings.edit_text(old, sections)


def stops(role: ComputerRole) -> tuple[str, str | None]:
    """The warning when this computer stops running `role`, and where its files stay, when it has some."""
    kept = {ComputerRole.STATION: ("instruments", instruments_dir()), ComputerRole.LAB: ("records", lab_folder())}
    files, folder = kept.get(role, ("", None))
    detail = f"Its {files} stay in {cli.called(folder)}" if folder and folder.exists() else None
    return f"This computer stops running its {role}.", detail


def preview(form: Form, old: str, new: str, base: dict[str, Any]) -> None:
    """The file as it will be. On a file that exists: changed lines get a green + or a red -. Then a warning for each
    role the computer stops running, and notes on new folders."""
    ui, a = form.ui, form.answers
    if old:
        cli.diff(ui, old, new)
    else:
        cli.yaml(ui, new)  # a first run: every line is new
    ui.print_line()
    notes = 0
    for role in ComputerRole:
        if role in base.get("roles", ()) and role not in a["roles"]:
            text, detail = stops(role)
            ui.print(text, mark="warn", detail=detail)
            notes += 1
    for folder in dict.fromkeys((a["machine_store"], a["machine_scratch"])) if "machine_store" in a else []:
        if folder in (base.get("machine_store"), base.get("machine_scratch")):
            continue
        if computer.missing(folder):
            ui.print(f"New folder: {folder}", mark="info")
            notes += 1
        if computer.free_bytes(folder) < LOW_SPACE:
            ui.print(f"{folder} has only {computer.free(folder)}", mark="warn")
            notes += 1
    if notes:
        ui.print_line()


def write(ui: RichToolkit, a: dict[str, Any], new: str, base: dict[str, Any]) -> dict[str, str]:
    """Writes the file and makes new folders; returns the Next: lines."""
    VoxelSettings.from_text(new)  # the questions' checks make a good file; this is the last guard
    path = VoxelSettings.path()
    voxel_home().mkdir(parents=True, exist_ok=True)
    atomic_write(path, new)
    ui.print(f"{'Saved' if base else 'Wrote'} {cli.called(path)}", mark="done")
    for folder in dict.fromkeys((a["machine_store"], a["machine_scratch"])) if "machine_store" in a else []:
        folder_path = Path(folder).expanduser()
        if not folder_path.exists():
            folder_path.mkdir(parents=True)
            ui.print(f"Made {folder}", mark="done")
    roles: frozenset[ComputerRole] = a["roles"]
    before: frozenset[ComputerRole] = base.get("roles", frozenset())
    if ComputerRole.NODES in roles:
        ui.print_line()
        rig_lines(ui, a["nodes"])
    steps = {}
    if ComputerRole.STATION in roles - before:
        steps["vxl instrument add"] = "add an instrument"
    if ComputerRole.LAB in roles - before:
        steps["vxl lab import FILE"] = "add your stores and metadata types"
    if ComputerRole.LAB in roles and a["network"] and not (ComputerRole.LAB in before and base.get("network")):
        steps['vxl lab invite "NAME"'] = "make a join code for each other station"
    if a.get("lab_token") and a["lab_token"] != base.get("lab_token"):
        write_token(ui, a["lab_token"])
    return steps


def write_token(ui: RichToolkit, token: str) -> None:
    """Keep the station's token for its lab in .env, in place of an older one."""
    path = voxel_home() / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    kept = [line for line in lines if not line.startswith(f"{LAB_ENV_NAME}=")]
    atomic_write(path, "\n".join([*kept, f"{LAB_ENV_NAME}={token}"]) + "\n")
    ui.print(f"Saved the lab's token in {cli.called(path)}", mark="done")


def warn_hosts(ui: RichToolkit, addresses: Collection[str]) -> None:
    """A warning for each node host this computer does not have now, like a port in use."""
    for host in dict.fromkeys(host for address in addresses if (host := computer.host_missing(address))):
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
    body = Syntax(rig.rstrip(), "yaml", theme=cli.YAML_THEME, background_color="default")
    cli.indented(ui, Panel(body, title="rig.yaml", title_align="left", border_style=GRAY, expand=False))
