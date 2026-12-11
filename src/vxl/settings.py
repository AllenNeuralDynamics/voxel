"""This computer's settings: ``voxel.yaml`` in the Voxel home. ``vxl setup`` writes it; a person can also edit it.

A file has a computer ``id`` and the sections of what the computer runs: a ``station`` (with the ``lab``'s settings
next to it, or not) or ``nodes``. Secrets, such as S3 keys, go in ``.env`` next to it."""

import os
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from dotenv import load_dotenv
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator
from rigup.config import NodeId
from ruamel.yaml import YAML
from vxlib.issues import IssueCode, Level, Problems
from vxlib.s3 import S3Credentials
from vxlib.schema import RandomId

from vxl.errors import NotSetUpError
from vxl.metadata import BASE_METADATA_SCHEMA, resolve_metadata_class


def voxel_home() -> Path:
    """Return the config and state home: ``$VOXEL_HOME`` when it is set, otherwise ``~/.voxel``.

    It holds ``voxel.yaml``, ``.env`` and ``instruments/``."""
    home = os.environ.get("VOXEL_HOME")
    return Path(home).expanduser() if home else Path.home() / ".voxel"


def instruments_dir() -> Path:
    """The station's instruments: a ``<name>.voxel`` folder each, under the Voxel home."""
    return voxel_home() / "instruments"


def load_voxel_env() -> None:
    """Load ``.env`` of the Voxel home into the process environment if present (a no-op when absent;
    existing vars win). A per-machine escape hatch for ambient settings the file layer can't
    reach: the AWS chain (``AWS_*``, ``S3_ENDPOINT_URL``) that
    s5cmd / boto3 / TensorStore read. ``VOXEL_HOME`` itself cannot be set there, because the file is found
    through it. Call once at startup, before any S3 client."""
    load_dotenv(voxel_home() / ".env", override=False)


class SettingsIssueCode(IssueCode):
    """Checks of ``voxel.yaml``."""

    LAB_METADATA = (
        "lab.metadata",
        "A task form names a class that cannot be loaded. The station leaves that form out of its menu.",
    )


class _Section(BaseModel):
    """A part of ``voxel.yaml``: an unknown key fails at its own path."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class MachineSettings(_Section):
    """What this computer gives the images it writes. Every field has a default."""

    store: Path = Field(
        default_factory=lambda: voxel_home() / "store",
        description="Local image data folder. Defaults to `store/` under the Voxel home.",
    )
    scratch: Path = Field(
        default_factory=lambda: voxel_home() / "scratch",
        description="Local staging folder for uploads. Defaults to `scratch/` under the Voxel home.",
    )
    max_ram_fraction: float = Field(
        default=0.75,
        gt=0.0,
        le=1.0,
        description="Share of currently available RAM that Voxel divides among its consumers by weight.",
    )
    store_credentials: dict[str, S3Credentials] = Field(
        default_factory=dict,
        description=(
            "Where this computer finds the keys of a store of `lab.stores`, by store name. A store left out uses the "
            "AWS environment variables, such as those in `.env`."
        ),
    )

    @field_validator("store", "scratch", mode="after")
    @classmethod
    def _expand(cls, path: Path) -> Path:
        return path.expanduser()

    @staticmethod
    def load() -> "MachineSettings":
        """This computer's machine settings: the ``machine`` section of ``voxel.yaml``, else the defaults. Only that
        section is checked, so a problem in another section does not stop the devices. Raises ``YAMLError`` when the
        file is not YAML, and ``ValidationError`` when the section does not validate."""
        try:
            text = VoxelSettings.text()
        except NotSetUpError:
            return MachineSettings()
        return MachineSettings.model_validate((_read_yaml(text) or {}).get("machine") or {})


class StoreSettings(_Section):
    """1 S3-compatible store: where it is, and the destinations operators can pick there. Each computer gives its own
    keys for it (see `machine.store_credentials`)."""

    endpoint: str | None = Field(default=None, description="The URL of a custom S3 service; leave out for AWS.")
    region: str | None = None
    roots: dict[str, str] = Field(
        default_factory=dict,
        description="Each destination label maps to a bucket or a bucket and prefix, such as `imaging/scans`.",
    )


class LabSettings(_Section):
    """The lab's settings, next to its station: its task forms and stores, which the station offers."""

    name: str | None = None
    metadata: dict[str, str] = Field(
        default_factory=dict,
        description="Maps each task form label to the dotted Python path of an `ExperimentMetadata` subclass.",
    )
    stores: dict[str, StoreSettings] = Field(default_factory=dict, description="The S3 stores, by name.")

    def metadata_menu(self) -> dict[str, str]:
        """The task forms that the lab's stations offer: the base form, then each of ``metadata`` that names a
        metadata class."""
        found = {name: target for name, target in self.metadata.items() if _metadata_error(target) is None}
        return {"Base": BASE_METADATA_SCHEMA, **found}

    def problems(self) -> Problems:
        """Each entry of ``metadata`` that names no metadata class: the stations leave it out of their menu."""
        problems = Problems()
        for name, target in self.metadata.items():
            if (error := _metadata_error(target)) is not None:
                message = f"The task form '{name}' is left out: {error}"
                problems.add(SettingsIssueCode.LAB_METADATA, message, "lab", "metadata", name, level=Level.WARNING)
        return problems


def _metadata_error(target: str) -> str | None:
    try:
        resolve_metadata_class(target)
    except (ImportError, AttributeError, TypeError, ValueError) as error:
        return str(error)
    return None


class ServerSettings(_Section):
    """How `vxl start` serves the station app."""

    port: int = Field(default=8000, ge=1, le=65535, description="Port to open in the browser.")
    command: str | None = Field(default=None, description="Executable to launch in place of the built-in Voxel server.")
    web: Path | None = Field(
        default=None, description="Folder containing a built web app to serve in place of the bundled app."
    )


class StationSettings(_Section):
    """The station on this computer."""

    name: str = Field(min_length=1, description="Station name shown to operators.")
    server: ServerSettings = Field(default_factory=ServerSettings)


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


class NodeSettings(_Section):
    """1 device node: the address it listens on, which the `rig.yaml` of each instrument that uses it gives too."""

    address: NodeAddress = Field(description="Such as `tcp://10.0.0.12:5555`. A node also uses the next port.")


class VoxelSettings(_Section):
    """``voxel.yaml``: this computer's id and what it runs."""

    schema_version: Literal[1] = 1
    id: RandomId = Field(
        description="The computer id, made once by `vxl setup`. On a station computer it is the station id."
    )
    machine: MachineSettings = Field(default_factory=MachineSettings)
    lab: LabSettings | None = Field(default=None, description="The lab's settings; only next to a station.")
    station: StationSettings | None = None
    nodes: dict[NodeId, NodeSettings] | None = None

    @model_validator(mode="after")
    def _parts_fit(self) -> Self:
        if self.nodes is not None and (self.lab is not None or self.station is not None):
            raise ValueError("A file with nodes has no lab and no station")
        if self.lab is not None and self.station is None:
            raise ValueError("The lab's settings need a station next to them")
        return self

    def metadata_menu(self) -> dict[str, str]:
        """The task forms that the station offers: those of the lab's settings, else the base form."""
        return self.lab.metadata_menu() if self.lab else {"Base": BASE_METADATA_SCHEMA}

    @property
    def stores(self) -> dict[str, StoreSettings]:
        """The S3 stores the station offers: those of the lab's settings."""
        return dict(self.lab.stores) if self.lab else {}

    def problems(self) -> Problems:
        """What is wrong with the file that the station works around."""
        return self.lab.problems() if self.lab else Problems()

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


def _read_yaml(text: str) -> Any:
    """YAML as plain data, by the YAML 1.2 rules that Voxel writes with."""
    return YAML(typ="safe", pure=True).load(text)


__all__ = [
    "LabSettings",
    "MachineSettings",
    "NodeAddress",
    "NodeSettings",
    "ServerSettings",
    "SettingsIssueCode",
    "StationSettings",
    "StoreSettings",
    "VoxelSettings",
    "check_node_address",
    "instruments_dir",
    "load_voxel_env",
    "voxel_home",
]
