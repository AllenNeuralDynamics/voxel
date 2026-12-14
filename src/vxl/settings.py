"""This computer's settings: ``voxel.yaml`` in the Voxel home. ``vxl setup`` writes it; a person can also edit it.

A file has a computer ``id`` and the sections of what the computer runs: a ``station`` (with the ``lab``'s settings
next to it, or not) or ``nodes``. Secrets, such as S3 keys, go in ``.env`` next to it."""

import io
from collections.abc import Mapping
from enum import StrEnum
from ipaddress import IPv4Address
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, Field, IPvAnyAddress, model_validator
from rigup.config import NodeId
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from vxl_core.errors import NotSetUpError
from vxl_core.machine import MachineSettings, voxel_home
from vxlib.schema import FrozenModel, RandomId


def station_dir(station_id: str) -> Path:
    """What this computer keeps of the station ``station_id``: its ``records.sqlite3``. For the station of this
    computer the station writes it; for another station the lab writes a copy."""
    return voxel_home() / "stations" / station_id


def instruments_dir() -> Path:
    """The station's instruments: a ``<name>.voxel`` folder each, under the Voxel home."""
    return voxel_home() / "instruments"


def check_lab_address(text: str) -> str:
    """`text` when it is the address of a lab's server; raises ValueError that says what to give."""
    scheme, _, rest = text.partition("://")
    if scheme not in ("http", "https") or not rest or "/" in rest.rstrip("/"):
        raise ValueError("Give the address of the lab's server, such as http://lab-host:8080")
    return text.rstrip("/")


LabAddress = Annotated[str, AfterValidator(check_lab_address)]
"""The address of a lab's server, such as ``http://lab-host:8000``."""


class LabSettings(FrozenModel):
    """The lab of this computer. Its records (people, projects, experiments, specimens, procedures, metadata types,
    folder layouts and stores) are in ``lab/records.sqlite3`` in the Voxel home, and ``vxl lab`` changes them. Other
    stations can join it when this computer's server is on the lab network (``server.host``)."""

    name: str = Field(default="Lab", min_length=1, description="The lab's name, shown to operators.")


class ServerSettings(FrozenModel):
    """How `vxl start` serves this computer's station and lab: the 1 web server and its app."""

    port: int = Field(default=8000, ge=1, le=65535, description="Port to open in the browser.")
    host: IPvAnyAddress = Field(
        default=IPv4Address("127.0.0.1"),
        description="The address to listen on: `127.0.0.1` for this computer only, `0.0.0.0` for the lab network.",
    )

    @property
    def on_network(self) -> bool:
        """Whether other computers can reach the server."""
        return not self.host.is_loopback

    command: str | None = Field(default=None, description="Executable to launch in place of the built-in Voxel server.")
    web: Path | None = Field(
        default=None, description="Folder containing a built web app to serve in place of the bundled app."
    )


class StationSettings(FrozenModel):
    """The station on this computer."""

    name: str = Field(min_length=1, description="Station name shown to operators.")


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
    """1 thing a computer does. A station and a lab can share a computer; nodes run alone. Each value is the
    ``voxel.yaml`` section of that role, and a box of the first question of ``vxl setup``."""

    STATION = "station"
    """It runs instruments."""
    LAB = "lab"
    """It keeps the lab's records, for its own station and for the stations that join it."""
    NODES = "nodes"
    """It runs devices for a station on another computer."""


class VoxelSettings(FrozenModel):
    """``voxel.yaml``: this computer's id and what it runs."""

    schema_version: Literal[1] = 1
    id: RandomId = Field(
        description="The computer id, made once by `vxl setup`. On a station computer it is the station id."
    )
    machine: MachineSettings = Field(default_factory=MachineSettings)
    lab: LabSettings | LabAddress | None = Field(
        default=None,
        description="The lab of this computer; or the address of a lab's server on another computer, which the "
        "station uplinks to with `VOXEL_STATION_TOKEN` from `.env`.",
    )
    station: StationSettings | None = None
    server: ServerSettings = Field(default_factory=ServerSettings)
    nodes: dict[NodeId, NodeSettings] | None = None

    @model_validator(mode="after")
    def _parts_fit(self) -> Self:
        if self.nodes is not None and (self.lab is not None or self.station is not None):
            raise ValueError("A file with nodes has no lab and no station")
        if self.nodes is not None and "server" in self.model_fields_set:
            raise ValueError("A file with nodes has no server: a node computer runs none")
        if isinstance(self.lab, LabSettings) and self.station is None and not self.server.on_network:
            raise ValueError("A lab without a station needs server.host, so stations can reach it")
        if isinstance(self.lab, str) and self.station is None:
            raise ValueError("A lab address needs a station next to it, to uplink to that lab")
        if self.station is not None and self.lab is None:
            raise ValueError("A station needs a lab: its own (lab: {}), or the address of a lab's server")
        return self

    @property
    def roles(self) -> frozenset[ComputerRole]:
        """What this computer does; empty when the file sets up nothing. A station that joined a lab on another
        computer has no lab role."""
        found = {
            ComputerRole.STATION: self.station is not None,
            ComputerRole.LAB: isinstance(self.lab, LabSettings),
            ComputerRole.NODES: bool(self.nodes),
        }
        return frozenset(role for role, runs in found.items() if runs)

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

    @classmethod
    def from_text(cls, text: str) -> Self:
        """The settings in a ``voxel.yaml`` text. Raises ``YAMLError`` when it is not YAML, and
        :class:`ValidationError` when it does not validate."""
        return cls.model_validate(_read_yaml(text) or {})

    @classmethod
    def load(cls) -> Self:
        """Read ``voxel.yaml``. Raises like :meth:`text` and :meth:`from_text`."""
        return cls.from_text(cls.text())

    @classmethod
    def edit_text(cls, old: str, sections: Mapping[str, Any]) -> str:
        """The ``voxel.yaml`` text ``old`` with ``sections`` changed; its comments and other settings stay.

        A mapping sets those keys in its section, and a key set to None is removed; a section left empty is removed.
        Any other value replaces its section, and None removes it. A new section goes in its place in the order of
        the fields. The text is not checked: :meth:`from_text` checks it."""
        loaded = YAML().load(old) if old else None
        doc = loaded if isinstance(loaded, CommentedMap) else CommentedMap()
        order = list(cls.model_fields)
        for key, change in sections.items():
            value = change
            if isinstance(change, Mapping):
                section = doc.get(key)
                value = section if isinstance(section, CommentedMap) else CommentedMap()
                for name, setting in change.items():
                    if setting is None:
                        value.pop(name, None)
                    else:
                        value[name] = setting
            if value is None or value == {}:
                doc.pop(key, None)
            elif key in doc:
                doc[key] = value
            else:
                later = [k for k in doc if k in order and order.index(k) > order.index(key)]
                doc.insert(list(doc).index(later[0]) if later else len(doc), key, value)
        stream = io.StringIO()
        YAML().dump(doc, stream)
        return stream.getvalue()


def _read_yaml(text: str) -> Any:
    """YAML as plain data, by the YAML 1.2 rules that Voxel writes with."""
    return YAML(typ="safe", pure=True).load(text)


__all__ = [
    "ComputerRole",
    "LabAddress",
    "LabSettings",
    "NodeAddress",
    "NodeSettings",
    "ServerSettings",
    "StationSettings",
    "VoxelSettings",
    "check_lab_address",
    "check_node_address",
    "instruments_dir",
    "station_dir",
]
