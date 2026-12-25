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
from pydantic import AfterValidator
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text
from rich_toolkit import RichToolkit
from vxlib.cli import (
    GRAY,
    Command,
    CommandError,
    Folder,
    Form,
    Group,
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
    toolkit,
)
from vxlib.domain.machine import hub_dir, instruments_dir, voxel_home
from vxlib.files import YamlDocument, atomic_write
from vxlib.schema import new_id

from vxl_app.cli import computer
from vxl_app.cli.computer import ComputerId, Ident
from vxl_app.settings import (
    HUB_ENV_NAME,
    ComputerRole,
    HubAddress,
    HubComputer,
    HubSettings,
    JoinRequest,
    JoinResponse,
    NodesComputer,
    StationComputer,
    VoxelSettings,
    join_path,
)
from vxlib import cli


def _join_code(text: str) -> str:
    address, _, secret = text.strip().removeprefix("http://").rpartition("/")
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit() or len(secret.replace("-", "")) != 8:  # 8 letters, as invite makes them
        raise ValueError("Give the code that vxl hub invite printed, such as hub-host:8080/K7QF-2M9X")
    return text.strip().removeprefix("http://")


JoinCode = Annotated[str, AfterValidator(_join_code)]
"""A join code as `vxl hub invite` prints it: the hub's address, then the secret, such as hub-host:8080/K7QF-2M9X."""


app = typer.Typer(
    add_completion=False,  # vxl itself has the completion options
    cls=Group,
    invoke_without_command=True,
    epilog="""
        vxl setup  # Ask every question; Enter keeps what voxel.yaml has
        vxl setup --role station  # Set up a station with its own hub
        vxl setup --role hub  # Set up a hub alone, for stations on other computers
        vxl setup --join hub-host:8080/K7QF-2M9X  # Join the hub on another computer
        vxl setup --no-input --station-name rig-5  # Change 1 answer; ask nothing
    """,
)

HOST = socket.gethostname().split(".")[0]  # this computer's name: the first station name to offer
P_COMPUTER, P_STATION, P_HUB, P_NODES = "This computer", "Station", "Hub", "Nodes"

# Every question with a flag, written once: its prompt, its flag, its help line and its answer type.
ROLE = Question(
    "role",
    "Role",
    "What this computer runs: station, hub or nodes",
    ComputerRole,
    P_COMPUTER,
    "<ROLE>",
    choices=lambda: list(ComputerRole),
)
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
STATION_NAME = Question("station_name", "Station name", "Station name", str, P_STATION, "<NAME>")
HUB_NAME = Question("hub_name", "Hub name", "The name of the station's own hub, or of this hub", str, P_HUB, "<NAME>")
NETWORK = Question(
    "network",
    "Open this computer to the lab network?",
    "Let other computers reach this computer's server: windows, and the stations of its hub",
    panel=P_COMPUTER,
    shape="switch",
)
JOIN = Question(
    "join", "Join code", "Join a hub on another computer with a code from vxl hub invite", JoinCode, P_HUB, "<CODE>"
)
NODE_ADDRESS = Question(
    "node_address",
    "Node",
    "Add a node, or change the one with this id",
    panel=P_NODES,
    metavar="<ID=ADDRESS>",
    shape="many",
)

ROLES = [  # the answers of the first question, in order: (role, name, hint)
    (ComputerRole.STATION, "Station", "runs instruments"),
    (ComputerRole.HUB, "Hub", "joins stations, keeps the hub's records"),
    (ComputerRole.NODES, "Nodes", "run devices for a station"),
]
FITS = {  # flags that fit only some roles
    "station_name": {ComputerRole.STATION},
    "hub_name": {ComputerRole.STATION, ComputerRole.HUB},
    "join": {ComputerRole.STATION},
    "node_address": {ComputerRole.NODES},
    "machine_store": {ComputerRole.STATION, ComputerRole.NODES},  # a hub writes no images
    "machine_scratch": {ComputerRole.STATION, ComputerRole.NODES},
    "network": {ComputerRole.STATION, ComputerRole.HUB},  # a node computer runs no server
}
RIG_NOTE = "Its name in the instrument's rig.yaml"
JOIN_TIMEOUT_S = 15.0
LOW_SPACE = 100e9  # my judgment: a store under 100 GB fills in a few runs


@app.callback()
def setup(
    ctx: typer.Context,
    role: Annotated[str | None, ROLE.option()] = None,
    computer_id: Annotated[str | None, COMPUTER_ID.option()] = None,
    machine_store: Annotated[str | None, MACHINE_STORE.option()] = None,
    machine_scratch: Annotated[str | None, MACHINE_SCRATCH.option()] = None,
    station_name: Annotated[str | None, STATION_NAME.option()] = None,
    hub_name: Annotated[str | None, HUB_NAME.option()] = None,
    network: Annotated[bool | None, NETWORK.option()] = None,
    join: Annotated[str | None, JOIN.option()] = None,
    node_address: Annotated[list[str] | None, NODE_ADDRESS.option()] = None,
    no_input: NoInput = False,
) -> None:
    """Set up this computer, or change it.

    Asks every question. On a computer that has voxel.yaml, its answers are the defaults, so Enter keeps them. Shows
    the changes and asks before writing. Each question has a flag, for scripts."""
    given = {  # by question key; a list flag that is not given is None, like the others
        "role": role,
        "id": computer_id,
        "machine_store": machine_store,
        "machine_scratch": machine_scratch,
        "station_name": station_name,
        "hub_name": hub_name,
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
    if isinstance(settings := VoxelSettings.from_text(result["voxel.yaml"]), NodesComputer):
        ui.print_line()
        warn_hosts(ui, [entry.address for entry in settings.nodes.values()])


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
        form.answers["hub_token"] = join_hub(ui, code, station_id, form.answers["station_name"])
    steps = write(ui, form.answers, new, base)
    ui.print_line()
    cli.next_lines(ui, steps | {"vxl start": "start what voxel.yaml says"})


def read_settings() -> StationComputer | HubComputer | NodesComputer | None:
    """voxel.yaml; None when there is no file yet."""
    if not VoxelSettings.path().exists():
        return None
    return computer.settings()


def from_file(settings: StationComputer | HubComputer | NodesComputer) -> dict[str, Any]:
    """The file's answers, by the keys of the questions: the defaults of the next run."""
    machine = (YamlDocument.read(VoxelSettings.path()).data or {}).get("machine") or {}

    def written(key: str, value: Path) -> str:
        """A folder as the file writes it, such as ~/voxel/store; the default folder when the file gives none."""
        return str(machine.get(key) or cli.short(value))

    hub = None if isinstance(settings, NodesComputer) else settings.hub
    return {
        "role": settings.role,
        "id": settings.id,
        "machine_store": written("store", settings.machine.store),
        "machine_scratch": written("scratch", settings.machine.scratch),
        "station_name": settings.station.name if isinstance(settings, StationComputer) else None,
        "hub_name": hub.name if isinstance(hub, HubSettings) else None,
        "hub_choice": "stay" if isinstance(hub, HubAddress) else "own",
        "network": None if isinstance(settings, NodesComputer) else settings.server.on_network,
        "hub_link": hub.address if isinstance(hub, HubAddress) else None,
        "nodes": {node: entry.address for node, entry in settings.nodes.items()}
        if isinstance(settings, NodesComputer)
        else None,
    }


# === The questions, in order ===


def questions(
    form: Form,
    node_flags: list[tuple[str, str]],
) -> None:
    role = ask_role(form)
    if role == ComputerRole.NODES and not node_flags and not form.defaults.get("nodes") and form.person:
        need_network()  # before any question: without a network there is nothing to set up
    form.text(COMPUTER_ID, default="")
    if role == ComputerRole.STATION:
        form.text(STATION_NAME, HOST)
    if role in FITS["machine_store"]:
        machine(form)
    if role == ComputerRole.STATION:
        station_hub(form)
    elif role == ComputerRole.HUB:
        form.text(HUB_NAME, f"{HOST} lab")
    if role == ComputerRole.NODES:
        ask_nodes(form, node_flags)
    else:
        server_network(form, role)


def ask_role(form: Form) -> ComputerRole:
    """What this computer runs: 1 role, as voxel.yaml has it (Station on a first run). Every flag given must fit it."""
    if (value := form.flag(ROLE)) is not None:
        role = form.answers[ROLE.key] = ComputerRole(checked(ROLE.flag, ComputerRole, value))
    else:
        role = form.choose(ROLE.key, "What does this computer run?", ROLES, ComputerRole.STATION)
    for key, fits in FITS.items():
        if form.given.get(key) not in (None, False) and role not in fits:
            raise bad(
                flag_of(key), "it needs " + " or ".join(f"{ROLE.flag} {fit}" for fit in ComputerRole if fit in fits)
            )
    return role


def machine(form: Form) -> None:
    form.text(MACHINE_STORE, cli.short(voxel_home() / "store"))
    form.text(MACHINE_SCRATCH, cli.short(voxel_home() / "scratch"))


def station_hub(form: Form) -> None:
    """The station's hub: its own, on this computer; the hub on another computer that it joined; or another hub that
    it joins with a code from `vxl hub invite`. The code is used after Write? (in :func:`run`); until then the hub's
    address is only an answer. So after No, the next pass asks for the code again, and offers no hub to stay in that
    the station never joined."""
    address = form.defaults.get("hub_link")
    if form.flag(JOIN) is not None and form.flag(HUB_NAME) is not None:
        raise bad(JOIN.flag, f"it does not fit {HUB_NAME.flag}: a station has 1 hub")
    if form.flag(JOIN) is not None:
        choice = form.answers["hub_choice"] = "join"
    elif form.flag(HUB_NAME) is not None:
        choice = form.answers["hub_choice"] = "own"
    else:
        options = [("own", "Its own hub", "on this computer")]
        if address and not form.defaults.get(JOIN.key):
            options.append(("stay", f"Stay in the hub at {address}", ""))
        options.append(("join", "Join a hub on another computer", "with a code from vxl hub invite"))
        choice = form.choose("hub_choice", "The station's hub", options, "own")
    if choice == "own":
        form.text(HUB_NAME, f"{form.answers['station_name']} lab")
    elif choice == "stay":
        form.answers["hub_link"], form.answers["hub_token"] = address, form.defaults.get("hub_token")
    else:
        form.answers["hub_link"] = hub_address(form.text(JOIN))


def hub_address(code: str) -> str:
    """The address of the hub that a join code names: the code without its secret."""
    return f"http://{code.rpartition('/')[0]}"


def server_network(form: Form, role: ComputerRole) -> None:
    """Whether other computers reach this computer's server. A hub computer is always open to the lab network, so the
    stations of other computers can reach it."""
    given = form.given.get("network")
    if role != ComputerRole.HUB:
        default = bool(form.defaults.get("network"))
        form.answers["network"] = given if given is not None else form.yes("network", NETWORK.label, default)
        return
    if given is False:
        raise bad("--no-network", "a hub computer must be open to the lab network")
    if not form.defaults.get("network"):
        form.ui.print("The hub is open to the lab network, so stations can reach it.", mark="info")
    form.answers["network"] = True


def join_hub(ui: RichToolkit, code: str, station_id: str, name: str) -> str:
    """Join the hub that ``code`` names, with 1 HTTP request: the station's token. Stops, before anything is written,
    when no hub answers there or the hub refuses."""
    where, _, secret = code.rpartition("/")
    address = hub_address(code)
    asked = JoinRequest(code=secret, name=name, host=socket.gethostname(), version=version("vxl-app"))
    with ui.progress(f"Joining the hub at {address}", transient=True):
        connection = http.client.HTTPConnection(where, timeout=JOIN_TIMEOUT_S)
        try:
            connection.request(
                "POST", join_path(station_id), asked.model_dump_json(), {"Content-Type": "application/json"}
            )
            answer = connection.getresponse()
            status, body = answer.status, answer.read()
        except (OSError, http.client.HTTPException) as error:
            hint = "Check the address, and that vxl start runs on the hub's computer"
            raise CommandError(f"No hub answers at {address}", hint, code=1) from error
        finally:
            connection.close()
    if status != HTTPStatus.OK:
        try:
            detail = json.loads(body)["detail"]
        except (ValueError, KeyError, TypeError):
            detail = f"it answered {status}; is {address} a Voxel hub?"
        raise CommandError(f"The hub refused to join: {detail}", None, code=1)
    joined = JoinResponse.model_validate_json(body)
    ui.print(f"Joined the hub {joined.hub_name}", mark="done")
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
    role: ComputerRole = a["role"]
    nodes: dict[str, str] = a.get("nodes") or {}
    hub = {"name": a["hub_name"]} if "hub_name" in a else {"address": a.get("hub_link")}
    alone = role == ComputerRole.NODES
    sections: dict[str, Any] = {
        "schema_version": 1,
        "machine": {"id": a["id"] or made_id},
        "station": {"name": a["station_name"], "hub": hub} if role == ComputerRole.STATION else None,
        "hub": hub if role == ComputerRole.HUB else None,
        "server": None if alone else {"host": str(IPv4Address(0)) if a["network"] else None},  # 0.0.0.0: the network
        "nodes": None,
    }
    if "machine_store" in a:
        sections["machine"].update(store=a["machine_store"], scratch=a["machine_scratch"])
    if alone:
        gone = {node: None for node in base.get("nodes") or {} if node not in nodes}
        sections["nodes"] = gone | {node: {"address": address} for node, address in nodes.items()}
    return VoxelSettings.edit_text(old, sections)


def runs(answers: dict[str, Any]) -> set[ComputerRole]:
    """What a computer runs, by its answers: its role, and the hub of a station that has its own."""
    role = answers.get("role")
    if role is None:
        return set()
    own_hub = role == ComputerRole.STATION and answers.get("hub_name")
    return {role, ComputerRole.HUB} if own_hub else {role}


def stops(role: ComputerRole) -> tuple[str, str | None]:
    """The warning when this computer stops running `role`, and where its files stay, when it has some."""
    kept = {ComputerRole.STATION: ("instruments", instruments_dir()), ComputerRole.HUB: ("records", hub_dir())}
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
        if role in runs(base) and role not in runs(a):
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
    now, before = runs(a), runs(base)
    if a["role"] == ComputerRole.NODES:
        ui.print_line()
        rig_lines(ui, a["nodes"])
    steps = {}
    if ComputerRole.STATION in now - before:
        steps["vxl instrument add"] = "add an instrument"
    if ComputerRole.HUB in now - before:
        steps["vxl hub import FILE"] = "add your stores and metadata types"
    if ComputerRole.HUB in now and a["network"] and not (ComputerRole.HUB in before and base.get("network")):
        steps['vxl hub invite "NAME"'] = "make a join code for each other station"
    if a.get("hub_token") and a["hub_token"] != base.get("hub_token"):
        write_token(ui, a["hub_token"])
    return steps


def write_token(ui: RichToolkit, token: str) -> None:
    """Keep the station's token for its hub in .env, in place of an older one."""
    path = voxel_home() / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    kept = [line for line in lines if not line.startswith(f"{HUB_ENV_NAME}=")]
    atomic_write(path, "\n".join([*kept, f"{HUB_ENV_NAME}={token}"]) + "\n")
    ui.print(f"Saved the hub's token in {cli.called(path)}", mark="done")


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
