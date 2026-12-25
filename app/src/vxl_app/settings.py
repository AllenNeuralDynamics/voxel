"""This computer's settings: ``voxel.yaml`` in the Voxel home. ``vxl setup`` writes it; a person can also edit it.

A file has ``machine`` settings including the computer ID, and the section of the 1 role that the computer runs: a
``station``, a ``hub`` or ``nodes``. Secrets, such as S3 keys, go in ``.env`` next to it. The paths of the servers
and the join to a hub are here too, so that ``vxl setup`` needs no web framework."""

from collections.abc import Mapping
from enum import StrEnum
from ipaddress import IPv4Address
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    Discriminator,
    Field,
    IPvAnyAddress,
    Tag,
    TypeAdapter,
    field_validator,
    model_validator,
)
from vxlib.domain.machine import MachineSettings, voxel_home
from vxlib.files import YamlDocument
from vxlib.issues import IssueCode, RequestError, RequestIssueCode
from vxlib.schema import FrozenModel, RandomId, identifier


class NotSetUpError(RequestError):
    """This computer has no ``voxel.yaml``: ``vxl setup`` writes it."""

    code = RequestIssueCode.NOT_READY
    HINT = "Run vxl setup to set up this computer"

    def __init__(self, home: Path) -> None:
        super().__init__(f"No voxel.yaml in {home}. {self.HINT}.")
        self.home = home


def check_hub_address(text: str) -> str:
    """`text` when it is the address of a hub's server; raises ValueError that says what to give."""
    scheme, _, rest = text.partition("://")
    if scheme not in ("http", "https") or not rest or "/" in rest.rstrip("/"):
        raise ValueError("Give the address of the hub's server, such as http://hub-host:8000")
    return text.rstrip("/")


HUB_ENV_NAME = "VOXEL_STATION_TOKEN"
"""The name, in ``.env``, of the token that proves this computer's station to a hub on another computer."""


class HubAddress(FrozenModel):
    """A hub on another computer, which the station joined. The station uplinks to it with the token of
    :data:`HUB_ENV_NAME` from ``.env``."""

    address: Annotated[str, AfterValidator(check_hub_address)] = Field(
        description="The address of the hub's server, such as `http://hub-host:8000`."
    )


HUB_PREFIX = "/api"
"""The path of the hub's routes on a server: every server is a hub to its windows. Its stations, folder layouts, stores
and setup file are right under it."""


class UplinkIssueCode(IssueCode):
    """The issues of the link between a station and its hub, and of the station server's gateway to the station."""

    VERSION = "uplink.version", "The station runs another Voxel version than the hub. Update one of them."
    JOIN_CODE = "uplink.join_code", "The join code is wrong, used or older than 1 hour. Run vxl hub invite again."
    UNKNOWN = "uplink.unknown", "The station has no token, or the hub does not know it, as it was removed."
    ALREADY_CONNECTED = "uplink.already_connected", "The hub has a live uplink with the same station id."
    STATION_OFFLINE = "uplink.station_offline", "The station does not answer. The cause says why."
    HUB_OFFLINE = "uplink.hub_offline", "The hub does not answer. The cause says why."


class JoinRequest(FrozenModel):
    """What a station sends to join a hub, as the body of ``POST`` at :func:`join_path`. ``code`` is the secret part
    of a join code from ``vxl hub invite``, such as ``K7QF-2M9X``."""

    code: str
    name: str
    host: str
    version: str


class JoinResponse(FrozenModel):
    """The hub's answer to a good :class:`JoinRequest`: its name, and the token that ``vxl setup`` saves in ``.env``
    as :data:`HUB_ENV_NAME`. A bad one gets a ``403`` problem with the code ``uplink.join_code`` or
    ``uplink.version``."""

    hub_name: str
    token: str


def join_path(station_id: str) -> str:
    """The path on the hub's server that a station joins at, by HTTP ``POST``."""
    return f"{HUB_PREFIX}/stations/{station_id}/uplink:join"


def uplink_path(station_id: str, socket: Literal["control", "state", "frames"]) -> str:
    """The path of 1 uplink socket on the hub's server."""
    return f"{HUB_PREFIX}/stations/{station_id}/uplink/{socket}"


class HubSettings(FrozenModel):
    """The hub on this computer. Its records (people, samples, procedures, metadata types,
    folder layouts and stores) are in ``hub/records.sqlite3`` in the Voxel home, and ``vxl hub`` changes them. Stations
    on other computers can join it when this computer's server is on the lab network (``server.host``)."""

    name: str = Field(default="Lab", min_length=1, description="The hub's name, shown to operators.")


class ServerSettings(FrozenModel):
    """How `vxl start` serves this computer's station and hub: the 1 web server and its app."""

    port: int = Field(default=8000, ge=1, le=65535, description="Port to open in the browser.")
    host: IPvAnyAddress = Field(
        default=IPv4Address("127.0.0.1"),
        description="The address to listen on: `127.0.0.1` for this computer only, `0.0.0.0` for the lab network.",
    )

    @property
    def on_network(self) -> bool:
        """Whether other computers can reach the server."""
        return not self.host.is_loopback

    web: Path | None = Field(
        default=None, description="Folder containing a built web app to serve in place of the bundled app."
    )


STATION_SERVICE_PORT = 5600
"""The port of the station service, on ``127.0.0.1`` only. Its 1 client is the server of the same computer."""


def station_service_address(station_id: str) -> str:
    """Where the server of a station computer finds the service of its station ``station_id``."""
    return f"http://127.0.0.1:{STATION_SERVICE_PORT}/api/stations/{station_id}"


class StationSettings(FrozenModel):
    """The station on this computer, and its hub."""

    name: str = Field(min_length=1, description="Station name shown to operators.")
    hub: HubSettings | HubAddress = Field(
        description="The station's hub: its own, on this computer (`{name}`), or one on another computer that it "
        "joined (`{address}`)."
    )


def check_node_address(text: str) -> str:
    """`text` when it is a node address; raises ValueError that says what to give."""
    host, _, port = text.removeprefix("tcp://").rpartition(":")
    if not text.startswith("tcp://") or not host or "/" in host or not port.isdigit():
        raise ValueError("Give an address such as tcp://10.0.0.12:5555")
    if not 1 <= int(port) <= 65534:
        raise ValueError("Give a port from 1 to 65534: a node also uses the next port")
    return text


NodeAddress = Annotated[str, AfterValidator(check_node_address)]
"""A node's address, such as ``tcp://10.0.0.12:5555``. A node also uses the next port."""


class NodeSettings(FrozenModel):
    """1 device node: the address it listens on, which the `rig.yaml` of each instrument that uses it gives too."""

    address: NodeAddress = Field(description="Such as `tcp://10.0.0.12:5555`. A node also uses the next port.")


class ComputerRole(StrEnum):
    """What a computer runs: 1 role each. Each value is the ``voxel.yaml`` section of that role, and an answer of the
    first question of ``vxl setup``."""

    STATION = "station"
    """It runs instruments, with its own hub or joined to a hub on another computer."""
    HUB = "hub"
    """It joins the stations of other computers and keeps the hub's records."""
    NODES = "nodes"
    """It runs devices for a station on another computer."""


class VoxelSettings(FrozenModel):
    """``voxel.yaml``: this computer's settings and the one role it runs."""

    role: ClassVar[ComputerRole]
    schema_version: Literal[1] = 1
    machine: MachineSettings

    @field_validator("machine")
    @classmethod
    def _configured_machine(cls, machine: MachineSettings) -> MachineSettings:
        machine.require_id()
        return machine

    @property
    def id(self) -> RandomId:
        """The configured computer ID. On a station this is also the station ID."""
        return self.machine.require_id()

    @staticmethod
    def path() -> Path:
        return voxel_home() / "voxel.yaml"

    @classmethod
    def text(cls) -> str:
        """The text of ``voxel.yaml``. Raises :class:`NotSetUpError` when there is none."""
        path = cls.path()
        if not path.is_file():
            raise NotSetUpError(path.parent)
        return path.read_text(encoding="utf-8")

    @staticmethod
    def from_text(text: str) -> "StationComputer | HubComputer | NodesComputer":
        """The settings in a ``voxel.yaml`` text, as the type of the 1 role whose section it has. Raises
        :class:`~vxlib.files.YamlError` when it is not YAML, and :class:`ValidationError` when it does not
        validate."""
        return _COMPUTER.validate_python(YamlDocument(text, "voxel.yaml").data or {})

    @classmethod
    def load(cls) -> "StationComputer | HubComputer | NodesComputer":
        """Read ``voxel.yaml``. Raises like :meth:`text` and :meth:`from_text`."""
        return cls.from_text(cls.text())

    @staticmethod
    def edit_text(old: str, sections: Mapping[str, Any]) -> str:
        """The ``voxel.yaml`` text ``old`` with ``sections`` changed; its comments and other settings stay.

        A mapping sets those keys in its section, and a key set to None is removed; a section left empty is removed.
        Any other value replaces its section, and None removes it. A new section goes in its place in the order of
        the fields. The text is not checked: :meth:`from_text` checks it."""
        document = YamlDocument(old, "voxel.yaml")
        data: dict[str, Any] = dict(document.data or {})
        for key, change in sections.items():
            value = change
            if isinstance(change, Mapping):
                section = data.get(key)
                merged = {**(section if isinstance(section, Mapping) else {}), **change}
                value = {name: setting for name, setting in merged.items() if setting is not None}
            if value is None or value == {}:
                data.pop(key, None)
            else:
                data[key] = value
        order = [*VoxelSettings.model_fields, *ComputerRole, "server"]
        ranked = sorted(data, key=lambda key: order.index(key) if key in order else len(order))
        return document.with_data({key: data[key] for key in ranked}).text


class StationComputer(VoxelSettings):
    """A computer that runs a station: its instruments, and its hub."""

    role: ClassVar[ComputerRole] = ComputerRole.STATION
    station: StationSettings
    server: ServerSettings = Field(default_factory=ServerSettings)

    @property
    def hub(self) -> HubSettings | HubAddress:
        """The station's hub: its own, on this computer, or the hub on another computer that it joined."""
        return self.station.hub


class HubComputer(VoxelSettings):
    """A computer that runs a hub, for the stations of other computers."""

    role: ClassVar[ComputerRole] = ComputerRole.HUB
    hub: HubSettings
    server: ServerSettings = Field(default_factory=ServerSettings)

    @model_validator(mode="after")
    def _open_to_the_network(self) -> Self:
        if not self.server.on_network:
            raise ValueError("A hub computer needs server.host on the lab network, so stations can reach it")
        return self


class NodesComputer(VoxelSettings):
    """A computer that runs device nodes for a station on another computer. It runs no server."""

    role: ClassVar[ComputerRole] = ComputerRole.NODES
    nodes: dict[Annotated[str, identifier("Node id")], NodeSettings] = Field(min_length=1)


def _role_of(found: Any) -> ComputerRole | None:
    """The role whose section ``found`` has; None when it has none or more than 1, or is not a mapping."""
    roles = [role for role in ComputerRole if role in found] if isinstance(found, Mapping) else []
    return roles[0] if len(roles) == 1 else None


_COMPUTER: TypeAdapter[StationComputer | HubComputer | NodesComputer] = TypeAdapter(
    Annotated[
        Annotated[StationComputer, Tag(ComputerRole.STATION)]
        | Annotated[HubComputer, Tag(ComputerRole.HUB)]
        | Annotated[NodesComputer, Tag(ComputerRole.NODES)],
        Discriminator(
            _role_of,
            custom_error_type="voxel_role",
            custom_error_message="Give 1 section of station, hub and nodes: a computer runs 1 role",
        ),
    ]
)
"""Reads a ``voxel.yaml`` as the type of its role."""


__all__ = [
    "HUB_ENV_NAME",
    "HUB_PREFIX",
    "STATION_SERVICE_PORT",
    "ComputerRole",
    "HubAddress",
    "HubComputer",
    "HubSettings",
    "JoinRequest",
    "JoinResponse",
    "NodeAddress",
    "NodeSettings",
    "NodesComputer",
    "NotSetUpError",
    "ServerSettings",
    "StationComputer",
    "StationSettings",
    "UplinkIssueCode",
    "VoxelSettings",
    "check_hub_address",
    "check_node_address",
    "join_path",
    "station_service_address",
    "uplink_path",
]
