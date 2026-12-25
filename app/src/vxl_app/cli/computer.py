"""This computer from the terminal: its settings, its checks, and the answer types and checks of a node.

Its settings: voxel.yaml, read with its problems shown, or the command stops. `VoxelSettings` reads, checks and edits
the text. This computer: its network addresses, its ports in use and its disk space. A node: its id, its address and
its 2 ports. A node uses its port and the next one, and all nodes of voxel.yaml run on this 1 computer, so the checks
of 1 node are made from the other nodes' addresses."""

import http.client
import ipaddress
import json
import shutil
import socket
import sys
from collections.abc import Callable
from importlib.util import find_spec
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Any

import psutil
import typer
from pydantic import AfterValidator, TypeAdapter, ValidationError
from rich_toolkit import RichToolkit
from vxlib.cli import CommandError, toolkit
from vxlib.files import YamlError
from vxlib.schema import RandomId, error_message

from vxl_app.settings import (
    ComputerRole,
    HubComputer,
    NodeAddress,
    NodesComputer,
    NotSetUpError,
    StationComputer,
    VoxelSettings,
    check_node_address,
)
from vxlib import cli

# === Its settings: voxel.yaml ===


def parse_settings(text: str) -> tuple[StationComputer | HubComputer | NodesComputer | None, list[cli.Issue]]:
    """The settings in a voxel.yaml text, or None and its problems."""
    try:
        return VoxelSettings.from_text(text), []
    except YamlError as error:
        return None, [cli.Issue([] if error.line is None else [f"line {error.line}"], error.problem)]
    except ValidationError as error:
        return None, [cli.Issue(list(e["loc"]), error_message(e), e["type"]) for e in error.errors()]


def check_settings(
    ui: RichToolkit, text: str, name: Path | str
) -> StationComputer | HubComputer | NodesComputer | None:
    """The settings in a voxel.yaml text; None after it shows the problems."""
    found, problems = parse_settings(text)
    if found is None:
        cli.problems(ui, name, problems)
    return found


def settings_text() -> str:
    """voxel.yaml's text, or the command stops."""
    try:
        return VoxelSettings.text()
    except NotSetUpError as error:
        raise CommandError(f"No voxel.yaml in {cli.called(error.home)}", error.HINT) from None


def settings() -> StationComputer | HubComputer | NodesComputer:
    """voxel.yaml, or the command stops: no file, or a file with problems (shown first)."""
    with toolkit() as ui:
        found = check_settings(ui, settings_text(), VoxelSettings.path())
    if found is None:
        raise typer.Exit(1)
    return found


# === This computer ===


def addresses() -> dict[str, str]:
    """This computer's IPv4 addresses that a station can reach (not 127.x): address -> network card name."""
    return {
        entry.address: card
        for card, entries in psutil.net_if_addrs().items()
        for entry in entries
        if entry.family == socket.AF_INET and not entry.address.startswith("127.")
    }


def network_hosts() -> list[str]:
    """The names that other computers may reach this one by: its host name, then each of its IPv4 addresses that is
    neither loopback nor link-local."""
    found = [address for address in addresses() if not ipaddress.ip_address(address).is_link_local]
    return [socket.gethostname(), *sorted(found)]


def local_ip() -> str:
    """The address of the computer's main connection."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            connection.connect(("10.255.255.255", 1))
            return connection.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def port_in_use(port: int) -> bool:
    """True when a server cannot listen on `port` now: a server holds it on all addresses, or on 127.0.0.1 only, as
    the station service does. A probe of all addresses misses a server on 127.0.0.1 only, and the other way round, so
    both are probed. Like the servers (uvicorn, ZeroMQ), each probe may take a port that just closed and waits out its
    time (TIME_WAIT): a restart is not refused. On Windows that option would take a port in use, so it is left out
    there."""
    return any(_port_held(host, port) for host in ("", "127.0.0.1"))


def _port_held(host: str, port: int) -> bool:
    with socket.socket() as probe:
        if sys.platform != "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return True
    return False


def voxel_server(port: int) -> str | None:
    """The version of the Voxel server that answers ``GET /api`` at ``port`` of this computer; None when none does."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/api")
        found = json.loads(connection.getresponse().read())
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        connection.close()
    version = found.get("voxel") if isinstance(found, dict) else None
    return version if isinstance(version, str) else None


INSTALL_OPTIONS = {
    ComputerRole.STATION: ("vxl", "fastapi"),
    ComputerRole.HUB: ("fastapi",),
    ComputerRole.NODES: ("vxl",),
}
"""Import names used to check the role extras of ``vxl-app``."""


def not_installed(role: ComputerRole) -> str | None:
    """The install option that ``role`` needs and this computer does not have, such as ``vxl-app[hub]``; None when its
    parts are here."""
    return None if all(find_spec(package) for package in INSTALL_OPTIONS[role]) else f"vxl-app[{role}]"


def free_bytes(folder: str) -> int:
    path = Path(folder).expanduser()
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free


def free(folder: str) -> str:
    size = free_bytes(folder)
    return f"{size / 1e12:.1f} TB free" if size >= 1e12 else f"{size / 1e9:.0f} GB free"


def missing(folder: str) -> bool:
    return not Path(folder).expanduser().exists()


# === A node ===


def _computer_id(text: str) -> str:
    if not text.strip():
        return ""
    try:
        return TypeAdapter(RandomId).validate_python(text.strip())
    except ValidationError:
        raise ValueError("Use the id from the old voxel.yaml, or none for a new id") from None


def _ident(text: str) -> str:
    if not text or not all(c.isalnum() or c in "_-" for c in text):
        raise ValueError("Use only letters, digits, '_' and '-'")
    return text


ComputerId = Annotated[str, AfterValidator(_computer_id)]  # "" means a new id
Ident = Annotated[str, AfterValidator(_ident)]  # a node id or an instrument name


def port_of(address: str) -> int:
    return int(address.rpartition(":")[2])


def ip_of(address: str) -> str:
    return address.removeprefix("tcp://").rpartition(":")[0]


def port_user(port: int, nodes: dict[str, str]) -> str | None:
    """The node whose 2 ports (its port and the next one) touch the 2 ports of `port`. The host is not compared: all
    nodes run on this 1 computer, and a node that listens on 0.0.0.0 holds the port on every network card."""
    return next((node for node, address in nodes.items() if abs(port - port_of(address)) < 2), None)


def _free_of(nodes: dict[str, str]) -> Callable[[str], str]:
    def free(address: str) -> str:
        port = port_of(address)
        if node := port_user(port, nodes):
            other = port_of(nodes[node])
            raise ValueError(f"{node} uses ports {other} and {other + 1}. A node needs its port and the next one.")
        return address

    return free


def node_address(nodes: dict[str, str]) -> Any:
    """A node address whose 2 ports are free of the other nodes' ports."""
    return Annotated[NodeAddress, AfterValidator(_free_of(nodes))]


def node_port(ip: str, nodes: dict[str, str]) -> Any:
    """A port for a node on `ip`; the answer becomes the node's full address."""

    def address(text: str) -> str:
        if not text.strip().isdigit():
            raise ValueError("Give a port number, such as 5555")
        return f"tcp://{ip}:{int(text)}"

    return Annotated[str, AfterValidator(address), AfterValidator(check_node_address), AfterValidator(_free_of(nodes))]


def host_missing(address: str) -> str | None:
    """The host of a node address when this computer cannot listen there now. 0.0.0.0 means every card."""
    host = ip_of(address)
    return None if host == "localhost" or host in addresses() or _any_or_loopback(host) else host


def _any_or_loopback(host: str) -> bool:
    """0.0.0.0 (every network card) or 127.x (this computer only); False for a host name."""
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_unspecified or address.is_loopback


def port_free(port: int) -> bool:
    """A node uses its port and the next one."""
    return not port_in_use(port) and not port_in_use(port + 1)
