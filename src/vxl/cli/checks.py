"""Checks of this computer, and answer types and checks of a node.

This computer: its network addresses, its ports in use and its disk space. A node: its id, its address and its 2
ports. A node uses its port and the next one, and all nodes of voxel.yaml run on this 1 computer, so the checks of 1
node are made from the other nodes' addresses."""

import shutil
import socket
import sys
from collections.abc import Callable
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Any

import psutil
from pydantic import AfterValidator, TypeAdapter, ValidationError
from vxlib.schema import RandomId

from vxl.settings import NodeAddress, check_node_address

# === This computer ===


def addresses() -> dict[str, str]:
    """This computer's IPv4 addresses that a station can reach (not 127.x): address -> network card name."""
    return {
        entry.address: card
        for card, entries in psutil.net_if_addrs().items()
        for entry in entries
        if entry.family == socket.AF_INET and not entry.address.startswith("127.")
    }


def local_ip() -> str:
    """The address of the computer's main connection."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            connection.connect(("10.255.255.255", 1))
            return connection.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def port_in_use(port: int) -> bool:
    """True when a server cannot listen on `port` now. Like the servers (uvicorn, ZeroMQ), the probe may take a port
    that just closed and waits out its time (TIME_WAIT): a restart is not refused. On Windows that option would take a
    port in use, so it is left out there."""
    with socket.socket() as probe:
        if sys.platform != "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("", port))
        except OSError:
            return True
    return False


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
