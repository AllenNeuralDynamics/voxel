"""This computer: the Voxel home, the ``machine`` section of its ``voxel.yaml``, its CPU, RAM and network name, and
the registry through which the Voxel processes on it share its RAM. Secrets, such as S3 keys, go in ``.env`` next to
``voxel.yaml``.

It loads no image writer, so that the ``vxl`` command and the web servers can import it. What turns a storage into a
writer's target is with the cameras, in :mod:`vxl_core.devices.camera.base`."""

import os
import signal
import socket
import sqlite3
import stat
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import psutil
from dotenv import load_dotenv
from pydantic import Field, field_validator
from ruamel.yaml import YAML
from vxlib.s3 import S3Credentials
from vxlib.schema import FrozenModel

from vxl_core.files import Database, DatabaseSchema


def voxel_home() -> Path:
    """Return the config and state home: ``$VOXEL_HOME`` when it is set, otherwise ``~/.voxel``.

    It holds this computer's files: ``voxel.yaml``, ``.env``, ``processes.sqlite3``, ``instruments/``, ``store/`` and
    ``scratch/`` by default, ``stations/``, ``lab/`` and ``cache/``."""
    home = os.environ.get("VOXEL_HOME")
    return Path(home).expanduser() if home else Path.home() / ".voxel"


def cache_dir() -> Path:
    """Files that Voxel keeps for itself and makes again, so each is safe to delete."""
    return voxel_home() / "cache"


def load_voxel_env() -> None:
    """Load ``.env`` of the Voxel home into the process environment if present (a no-op when absent;
    existing vars win). A per-machine escape hatch for ambient settings the file layer can't
    reach: the AWS chain (``AWS_*``, ``S3_ENDPOINT_URL``) that
    s5cmd / boto3 / TensorStore read. ``VOXEL_HOME`` itself cannot be set there, because the file is found
    through it. Call once at startup, before any S3 client."""
    load_dotenv(voxel_home() / ".env", override=False)


class MachineSettings(FrozenModel):
    """What this computer gives the images it writes. Every field has a default. An unknown key fails at its own
    path."""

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
            "Where this computer finds the keys of a store of its lab, by store name. A store left out uses the "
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
        path = voxel_home() / "voxel.yaml"
        if not path.is_file():
            return MachineSettings()
        found = YAML(typ="safe", pure=True).load(path.read_text(encoding="utf-8"))
        return MachineSettings.model_validate((found or {}).get("machine") or {})


def end_with_parent() -> None:
    """Stop this program (SIGTERM, as `vxl start` stops a child) when the program that started it ends, also when
    that one is killed. `vxl start` gives each child a pipe (or a socket) as its stdin, which closes when `vxl start`
    ends. A program whose stdin is neither (a terminal, or /dev/null under a service manager) keeps running."""
    try:
        mode = os.fstat(0).st_mode
    except OSError:  # no stdin at all
        return
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):  # asyncio gives a socket pair on macOS
        return

    def wait() -> None:
        while os.read(0, 4096):  # b"" when the pipe closes; os.read takes no lock that blocks the exit
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=wait, name="end-with-parent", daemon=True).start()


PROCESSES_SCHEMA = DatabaseSchema(
    name="Voxel processes",
    application_id=0x56584C50,  # ASCII "VXLP"
    migrations=(
        # Each migration drops the tables and makes them again: the rows are live, and each process writes its rows
        # again on its next access.
        """
        DROP TABLE IF EXISTS claims;
        DROP TABLE IF EXISTS processes;
        CREATE TABLE processes (
            pid INTEGER PRIMARY KEY,
            started REAL NOT NULL,
            name TEXT NOT NULL
        ) STRICT;
        CREATE TABLE claims (
            pid INTEGER NOT NULL REFERENCES processes (pid) ON DELETE CASCADE,
            resource TEXT NOT NULL,
            consumer TEXT NOT NULL,
            amount REAL NOT NULL CHECK (amount > 0),
            PRIMARY KEY (pid, resource, consumer)
        ) STRICT, WITHOUT ROWID;
        """,
    ),
)
"""``processes.sqlite3``: the Voxel processes of this computer and their claims. Only rows that end with their
process belong here."""

_PROCESS_START_TOLERANCE_S = (
    1.0  # psutil can report the start time of one process slightly differently in two processes
)


class ProcessEntry(FrozenModel):
    """A live Voxel process on this machine, with the amount each of its consumers claims of each resource."""

    pid: int
    name: str
    claims: dict[str, dict[str, float]]


class MachineRegistry:
    """The Voxel processes on this machine and their claims on shared resources.

    A claim is an amount of a named resource for one consumer of one process. What an amount means belongs to the
    class that manages that resource. A claim ends with its process.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._process = psutil.Process()

    @property
    def pid(self) -> int:
        """The process ID that this registry writes for."""
        return self._process.pid

    def join(self, name: str) -> None:
        """Register this process under ``name``, replacing an earlier registration."""
        row = (self.pid, self._process.create_time(), name)
        with self._transaction() as db:
            db.execute(
                "INSERT INTO processes VALUES (?, ?, ?) ON CONFLICT (pid) DO UPDATE SET name = excluded.name", row
            )

    def leave(self) -> None:
        """Remove this process and its claims."""
        with self._transaction() as db:
            db.execute("DELETE FROM processes WHERE pid = ?", (self.pid,))

    def processes(self) -> list[ProcessEntry]:
        """Return the live registered processes of this machine."""
        with self._transaction() as db:
            names = db.execute("SELECT pid, name FROM processes ORDER BY pid").fetchall()
            rows = db.execute("SELECT pid, resource, consumer, amount FROM claims").fetchall()
        claims: dict[int, dict[str, dict[str, float]]] = {pid: {} for pid, _ in names}
        for pid, resource, consumer, amount in rows:
            claims[pid].setdefault(resource, {})[consumer] = amount
        return [ProcessEntry(pid=pid, name=name, claims=claims[pid]) for pid, name in names]

    def claim(self, resource: str, consumer_id: str, amount: float) -> None:
        """Set the amount that a consumer of this process claims of ``resource``, registering the process if needed."""
        with self._transaction() as db:
            started, name = self._process.create_time(), self._process.name()
            db.execute("INSERT OR IGNORE INTO processes VALUES (?, ?, ?)", (self.pid, started, name))
            db.execute("INSERT OR REPLACE INTO claims VALUES (?, ?, ?, ?)", (self.pid, resource, consumer_id, amount))

    def unclaim(self, resource: str, consumer_id: str) -> None:
        """Remove a claim of this process; do nothing if there is none."""
        with self._transaction() as db:
            db.execute(
                "DELETE FROM claims WHERE pid = ? AND resource = ? AND consumer = ?", (self.pid, resource, consumer_id)
            )

    def claims(self, resource: str) -> dict[tuple[int, str], float]:
        """Return every live claim on ``resource``, by process ID and consumer."""
        with self._transaction() as db:
            rows = db.execute("SELECT pid, consumer, amount FROM claims WHERE resource = ?", (resource,)).fetchall()
        return {(pid, consumer): amount for pid, consumer, amount in rows}

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection]:
        """Open the registry with the write lock held and the rows of ended processes removed. A file of an older
        version is made again (:data:`PROCESSES_SCHEMA`)."""
        with Database(self._path, PROCESSES_SCHEMA, timeout_s=10.0).transaction() as db:
            for pid, started in db.execute("SELECT pid, started FROM processes").fetchall():
                try:  # a reused pid has another start time, and a pid of another user's process is not ours
                    alive = abs(psutil.Process(pid).create_time() - started) < _PROCESS_START_TOLERANCE_S
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    alive = False
                if not alive:
                    db.execute("DELETE FROM processes WHERE pid = ?", (pid,))
            yield db


class RamBudget:
    """Share the machine's current RAM budget by weight across live Voxel processes. A share is a sizing estimate.
    Reading a share republishes this instance's weights so its claims survive replacement of the registry file."""

    _RESOURCE = "ram"

    def __init__(self, machine: "Machine") -> None:
        self._machine = machine
        self._weights: dict[str, float] = {}

    def reserve(self, consumer_id: str, weight: float = 1.0) -> int:
        """Register a consumer of this process and return its share in bytes."""
        if weight <= 0:
            raise ValueError(f"weight must be > 0, got {weight}")
        self._weights[consumer_id] = weight
        return self.reserved(consumer_id)

    def release(self, consumer_id: str) -> None:
        """Remove a consumer of this process; do nothing if it is not registered."""
        self._weights.pop(consumer_id, None)
        self._machine.registry.unclaim(self._RESOURCE, consumer_id)

    def reserved(self, consumer_id: str) -> int:
        """Return the current share of a consumer of this process, in bytes.

        Raises KeyError if the consumer is not registered.
        """
        own = self._weights[consumer_id]
        registry = self._machine.registry
        for consumer, weight in self._weights.items():
            registry.claim(self._RESOURCE, consumer, weight)
        return int(self._machine.ram_budget_bytes * own / sum(registry.claims(self._RESOURCE).values()))


class Machine:
    """This computer at run time, with its settings. Local store and scratch paths default to directories under the
    Voxel home. Writers create them."""

    def __init__(self, settings: MachineSettings) -> None:
        self.settings = settings

    @property
    def store(self) -> Path:
        return self.settings.store

    @property
    def scratch(self) -> Path:
        return self.settings.scratch

    @property
    def dir(self) -> Path:
        return voxel_home()

    @staticmethod
    def cpu_count() -> int:
        return psutil.cpu_count(logical=True) or 1

    @staticmethod
    def platform() -> str:
        return sys.platform

    @staticmethod
    def hostname() -> str:
        return socket.gethostname()

    @staticmethod
    def total_ram_bytes() -> int:
        return psutil.virtual_memory().total

    @staticmethod
    def available_ram_bytes() -> int:
        return psutil.virtual_memory().available

    @property
    def ram_budget_bytes(self) -> int:
        """Available RAM times ``max_ram_fraction``, read now."""
        return int(self.available_ram_bytes() * self.settings.max_ram_fraction)

    @property
    def registry(self) -> MachineRegistry:
        """The registry of the Voxel processes on this computer, in ``processes.sqlite3``."""
        return MachineRegistry(self.dir / "processes.sqlite3")

    @property
    def ram(self) -> RamBudget:
        """A new budget of this machine's RAM. Keep it for as long as its consumers live."""
        return RamBudget(self)

    @staticmethod
    def local_ip() -> str:
        """Return the best-effort outbound IPv4 address, falling back to loopback."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
                connection.settimeout(0.1)
                connection.connect(("8.8.8.8", 80))
                return connection.getsockname()[0]
        except OSError:
            return "127.0.0.1"


__all__ = [
    "Machine",
    "MachineRegistry",
    "MachineSettings",
    "ProcessEntry",
    "RamBudget",
    "cache_dir",
    "end_with_parent",
    "load_voxel_env",
    "voxel_home",
]
