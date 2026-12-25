"""This computer: the Voxel home, the folders that Voxel keeps in it, and the ``machine`` section of its
``voxel.yaml``."""

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field, field_validator

from vxlib.files import YamlDocument
from vxlib.s3 import S3Credentials
from vxlib.schema import FrozenModel, RandomId


def voxel_home() -> Path:
    """Return the config and state home: ``$VOXEL_HOME`` when it is set, otherwise ``~/.voxel``.

    It holds this computer's files: ``voxel.yaml``, ``.env``, ``processes.sqlite3``, ``instruments/``, ``store/`` and
    ``scratch/`` by default, ``stations/``, ``hub/`` and ``cache/``."""
    home = os.environ.get("VOXEL_HOME")
    return Path(home).expanduser() if home else Path.home() / ".voxel"


def cache_dir() -> Path:
    """Files that Voxel keeps for itself and makes again, so each is safe to delete."""
    return voxel_home() / "cache"


def station_dir(station_id: str) -> Path:
    """What this computer keeps of the station ``station_id``: its ``records.sqlite3``. For the station of this
    computer the station writes it; for another station the hub writes a replica."""
    return voxel_home() / "stations" / station_id


def hub_dir() -> Path:
    """What this computer keeps of its own hub: its ``records.sqlite3``."""
    return voxel_home() / "hub"


def instruments_dir() -> Path:
    """The station's instruments: a ``<name>.voxel`` folder each, under the Voxel home."""
    return voxel_home() / "instruments"


def load_voxel_env() -> None:
    """Load ``.env`` of the Voxel home into the process environment if present (a no-op when absent;
    existing vars win). A per-machine escape hatch for ambient settings the file layer can't
    reach: the AWS chain (``AWS_*``, ``S3_ENDPOINT_URL``) that s5cmd / boto3 / TensorStore read, and the station's
    token for its hub. ``VOXEL_HOME`` itself cannot be set there, because the file is found through it. Call once at
    startup, before any S3 client."""
    load_dotenv(voxel_home() / ".env", override=False)


class MachineSettings(FrozenModel):
    """What this computer gives the images it writes. Every field has a default. An unknown key fails at its own
    path."""

    id: RandomId | None = Field(
        default=None, description="The computer ID from vxl setup. Standalone Python can run without one."
    )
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
            "Where this computer finds the keys of a store of its hub, by store name. A store left out uses the "
            "AWS environment variables, such as those in `.env`."
        ),
    )

    @field_validator("store", "scratch", mode="after")
    @classmethod
    def _expand(cls, path: Path) -> Path:
        return path.expanduser()

    def require_id(self) -> RandomId:
        """Return the persistent ID required when running a configured computer."""
        if self.id is None:
            raise ValueError("A configured computer needs machine.id")
        return self.id

    @staticmethod
    def load() -> "MachineSettings":
        """This computer's machine settings: the ``machine`` section of ``voxel.yaml``, else the defaults. Only that
        section is checked, so a problem in another section does not stop the devices. Raises
        :class:`~vxlib.files.YamlError` when the file is not YAML, and ``ValidationError`` when the section does not
        validate."""
        path = voxel_home() / "voxel.yaml"
        if not path.is_file():
            return MachineSettings()
        found = YamlDocument.read(path).data
        return MachineSettings.model_validate((found or {}).get("machine") or {})


__all__ = [
    "MachineSettings",
    "cache_dir",
    "hub_dir",
    "instruments_dir",
    "load_voxel_env",
    "station_dir",
    "voxel_home",
]
