"""This computer at run time: its Voxel home, its RAM budget, where its writers write, and the registry used by local
Voxel processes to share resources. Its settings come from ``voxel.yaml`` (:mod:`vxl.settings`)."""

import logging
import os
import signal
import socket
import sqlite3
import stat
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import psutil
from cloudpathlib import S3Path
from ome_zarr_writer import DirectS3, Local, StagedS3, Storage
from vxlib.s3 import EnvCredentials, S3Store
from vxlib.schema import FrozenModel

from vxl.settings import voxel_home
from vxl.storage import (
    ImageLocation,
    LocalLocation,
    LocationRole,
    ObjectLocation,
    StorageSpec,
)

if TYPE_CHECKING:
    from vxl.settings import MachineSettings

log = logging.getLogger(__name__)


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


_REGISTRY_VERSION = 1
_REGISTRY_SCHEMA = """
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
"""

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
        """Open the registry with the write lock held and the rows of ended processes removed.

        A file of another version is emptied and rebuilt: live processes write their rows again on their next access.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self._path, timeout=10.0, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys = ON")  # without it, the claims of a removed process would stay
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] != _REGISTRY_VERSION:
                db.execute("DROP TABLE IF EXISTS claims")
                db.execute("DROP TABLE IF EXISTS processes")
                for statement in _REGISTRY_SCHEMA.split(";"):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {_REGISTRY_VERSION}")
            for pid, started in db.execute("SELECT pid, started FROM processes").fetchall():
                try:  # a reused pid has another start time, and a pid of another user's process is not ours
                    alive = abs(psutil.Process(pid).create_time() - started) < _PROCESS_START_TOLERANCE_S
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    alive = False
                if not alive:
                    db.execute("DELETE FROM processes WHERE pid = ?", (pid,))
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()


class RamBudget:
    """Share the machine's current RAM budget by weight across live Voxel processes. A share is a sizing estimate.
    Reading a share republishes this instance's weights so its claims survive replacement of the registry file."""

    _RESOURCE = "ram"

    def __init__(self, machine: "System") -> None:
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


class System:
    """This computer at run time, with its machine settings. Local store and scratch paths default to directories under
    the Voxel home. Writers create them."""

    def __init__(self, machine: "MachineSettings") -> None:
        self.machine = machine

    @property
    def store(self) -> Path:
        return self.machine.store

    @property
    def scratch(self) -> Path:
        return self.machine.scratch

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
        return int(self.available_ram_bytes() * self.machine.max_ram_fraction)

    @property
    def registry(self) -> "MachineRegistry":
        """The registry of the Voxel processes on this machine. Its file is named after the machine, so two
        machines that share a home by mistake do not share a registry."""
        return MachineRegistry(self.dir / "run" / f"machine-{self.hostname()}.db")

    @property
    def ram(self) -> "RamBudget":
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

    def resolve_storage(self, spec: StorageSpec, subpath: PurePosixPath | None = None) -> Storage:
        """Use this machine's store for local output and its scratch root for staged uploads. A remote destination
        carries its store's address, which the instrument adds; this machine gives only the keys. Raise ``ValueError``
        for a remote destination without its address."""
        relpath = subpath or PurePosixPath()
        if (remote := spec.remote) is None:
            return Local(target=self.store / relpath)
        if remote.address is None:
            raise ValueError(f"The target in store '{remote.store}' has no address: the instrument adds it first")
        credentials = self.machine.store_credentials.get(remote.store, EnvCredentials())
        store = S3Store(endpoint=remote.address.endpoint, region=remote.address.region, credentials=credentials)
        target = S3Path(f"s3://{remote.root}") / relpath.as_posix()
        if remote.stage:
            return StagedS3(scratch=self.scratch / relpath, target=target, store=store)
        return DirectS3(target=target, store=store)

    def describe_image_location(self, spec: StorageSpec, target: Path | S3Path) -> ImageLocation:
        """The location of an image that a writer writes at ``target``, for the acquisition record."""
        if spec.remote is None:
            if not isinstance(target, Path):
                raise TypeError(f"local storage resolved to a non-local target: {target}")
            return LocalLocation(
                role=LocationRole.DESTINATION,
                host=self.hostname(),
                path=str(target),
            )

        if not isinstance(target, S3Path):
            raise TypeError(f"object storage resolved to a non-object target: {target}")
        return ObjectLocation(
            role=LocationRole.DESTINATION,
            host=self.hostname(),
            store=spec.remote.store,
            bucket=target.bucket,
            key=target.key,
        )


__all__ = [
    "MachineRegistry",
    "ProcessEntry",
    "RamBudget",
    "System",
    "end_with_parent",
]
