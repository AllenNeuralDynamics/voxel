"""This computer: the Voxel home, the ``machine`` section of its ``voxel.yaml``, its CPU, RAM and network name, and
the registry through which the Voxel processes on it share its RAM. Secrets, such as S3 keys, go in ``.env`` next to
``voxel.yaml``.

It loads no image writer, so that the ``vxl`` command and the web servers can import it. What turns a storage into a
writer's target is with the cameras, in :mod:`vxl.devices.camera.base`."""

import socket
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import psutil
from vxlib.domain.machine import MachineSettings, voxel_home
from vxlib.schema import FrozenModel
from vxlib.sqlite import Database, DatabaseSchema

PROCESSES_SCHEMA = DatabaseSchema(
    application_id=0x56584C50,  # ASCII "VXLP"
    sql="""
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
        with self._database() as db:
            db.execute(
                "INSERT INTO processes VALUES (?, ?, ?) ON CONFLICT (pid) DO UPDATE SET name = excluded.name",
                (self.pid, self._process.create_time(), name),
            )

    def leave(self) -> None:
        """Remove this process and its claims."""
        with self._database() as db:
            db.execute("DELETE FROM processes WHERE pid = ?", (self.pid,))

    def processes(self) -> list[ProcessEntry]:
        """Return the live registered processes of this machine."""
        with self._database() as db:
            rows = db.query(_ClaimRow, _PROCESSES_AND_CLAIMS)
        entries: dict[int, ProcessEntry] = {}
        for row in rows:
            entry = entries.setdefault(row.pid, ProcessEntry(pid=row.pid, name=row.name, claims={}))
            if row.resource is not None and row.consumer is not None and row.amount is not None:
                entry.claims.setdefault(row.resource, {})[row.consumer] = row.amount
        return list(entries.values())

    def claim(self, resource: str, consumer_id: str, amount: float) -> None:
        """Set the amount that a consumer of this process claims of ``resource``, registering the process if needed."""
        with self._database() as db:
            started, name = self._process.create_time(), self._process.name()
            db.execute("INSERT OR IGNORE INTO processes VALUES (?, ?, ?)", (self.pid, started, name))
            db.execute("INSERT OR REPLACE INTO claims VALUES (?, ?, ?, ?)", (self.pid, resource, consumer_id, amount))

    def unclaim(self, resource: str, consumer_id: str) -> None:
        """Remove a claim of this process; do nothing if there is none."""
        with self._database() as db:
            db.execute(
                "DELETE FROM claims WHERE pid = ? AND resource = ? AND consumer = ?", (self.pid, resource, consumer_id)
            )

    def claims(self, resource: str) -> dict[tuple[int, str], float]:
        """Return every live claim on ``resource``, by process ID and consumer."""
        with self._database() as db:
            rows = db.query(_ClaimRow, _CLAIMS_ON, (resource,))
        return {(row.pid, row.consumer): row.amount for row in rows if row.consumer and row.amount is not None}

    @contextmanager
    def _database(self) -> Generator[Database]:
        """Open the registry with the rows of ended processes removed. Each statement is 1 change of its own, so it
        runs on any thread, the event loop's too."""
        with Database(self._path, PROCESSES_SCHEMA, timeout_s=10.0) as db:
            ended = [row.pid for row in db.query(_ProcessRow, "SELECT pid, started FROM processes") if not _alive(row)]
            db.execute_many("DELETE FROM processes WHERE pid = ?", [(pid,) for pid in ended])
            yield db


class _ProcessRow(FrozenModel):
    pid: int
    started: float


class _ClaimRow(FrozenModel):
    pid: int
    name: str
    resource: str | None
    consumer: str | None
    amount: float | None


_PROCESSES_AND_CLAIMS = (
    "SELECT pid, name, resource, consumer, amount FROM processes LEFT JOIN claims USING (pid) ORDER BY pid"
)
"""Each process with each of its claims; a process with none has 1 row whose claim columns are ``NULL``."""

_CLAIMS_ON = "SELECT pid, name, resource, consumer, amount FROM processes JOIN claims USING (pid) WHERE resource = ?"


def _alive(row: _ProcessRow) -> bool:
    """Whether the process of ``row`` still runs: a reused pid has another start time, and a pid of another user's
    process is not ours."""
    try:
        return abs(psutil.Process(row.pid).create_time() - row.started) < _PROCESS_START_TOLERANCE_S
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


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
    "ProcessEntry",
    "RamBudget",
]
