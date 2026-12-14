"""Where the acquisitions of a station are kept: :class:`AcquisitionStore` keeps the revisions of each
:class:`~vxl_core.acquisition.Acquisition` in SQLite. Accepted revisions can also be written beside the images under
``.voxel/acquisition.json``. File errors are logged after the database commit. At the end of a run, ``write_log``
writes ``acquisition.log.jsonl`` in the same folder."""

import asyncio
import datetime as dt
import json
import logging
import os
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import UUID

from cloudpathlib import S3Path
from vxl_core.acquisition import Acquisition, AcquisitionIssueCode
from vxl_core.errors import AcquisitionNotFoundError
from vxl_core.files import Database
from vxl_core.storage import StorageSpec
from vxlib.issues import Failure
from vxlib.lifecycle import Teardown
from vxlib.reactivity import Emitter, Listener

from vxl.replication import next_change
from vxl.station.logs import LogEntry

logger = logging.getLogger(__name__)


type RootResolver = Callable[[StorageSpec], Path | S3Path]
"""Where a storage request lands on this computer: a folder, or a place in an object store."""


RECORD_FOLDER = ".voxel"
"""The folder in each acquisition's own folder that holds its record files."""


ACQUISITION_FILE = "acquisition.json"


LOG_FILE = "acquisition.log.jsonl"


def write_acquisition_json(root: Path | S3Path, acquisition: Acquisition) -> None:
    """Write ``acquisition.json`` at ``root``: the record with its statuses. On a disk, a reader sees the old file or
    the new one, never a part."""
    _write(root, ACQUISITION_FILE, f"{json.dumps(acquisition.for_readers(), indent=2)}\n")


def write_acquisition_log(root: Path | S3Path, entries: Sequence[LogEntry]) -> None:
    """Write ``acquisition.log.jsonl`` at ``root``: 1 log line as JSON on each line."""
    _write(root, LOG_FILE, "".join(f"{entry.model_dump_json()}\n" for entry in entries))


def _write(root: Path | S3Path, name: str, payload: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    if isinstance(root, S3Path):
        (root / name).write_text(payload, encoding="utf-8")  # an object store replaces an object whole
        return
    path = root / name
    temporary = path.with_name(f".{name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


_SAVE = (
    "INSERT INTO acquisitions "
    "(id, revision, instrument, status, created_at, acquisition_json, summary_json, change_seq) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (id) DO UPDATE SET revision = excluded.revision, status = excluded.status, "
    "acquisition_json = excluded.acquisition_json, summary_json = excluded.summary_json, "
    "change_seq = excluded.change_seq "
    "WHERE excluded.revision > acquisitions.revision AND acquisitions.archived_at IS NULL"
)


class AcquisitionStore:
    """The acquisitions of a station. ``resolve_root`` gives where an acquisition's storage lands on this computer."""

    def __init__(self, database: Database, *, resolve_root: RootResolver) -> None:
        self._database = database
        self._resolve_root = resolve_root
        self._saved = Emitter[Acquisition]()
        self._lock = asyncio.Lock()

    def subscribe(self, callback: Listener[Acquisition]) -> Teardown:
        """Call ``callback`` with each snapshot once it is kept. Give back the call that stops it."""
        return self._saved.subscribe(callback)

    async def save(self, acquisition: Acquisition, *, write_file: bool = True) -> bool:
        """Commit a new revision and notify subscribers after the optional file write. A failed file write
        is logged. Return False for archived records or revisions already reached, skipping both side effects."""
        async with self._lock:  # saves end in the order they began, so the file never goes back a revision
            if not await asyncio.to_thread(self._upsert, acquisition):
                return False
            if write_file:
                await self._write_file(acquisition)
        await self._saved.emit(acquisition)
        return True

    async def get(self, acquisition_id: UUID) -> Acquisition:
        """Raise ``AcquisitionNotFoundError`` for an unknown or archived acquisition."""
        found = await asyncio.to_thread(self._select, acquisition_id)
        if found is None:
            raise AcquisitionNotFoundError(f"No acquisition '{acquisition_id}'")
        return found

    async def list_all(self) -> list[Acquisition]:
        """Every acquisition that is not archived, newest first."""
        return await asyncio.to_thread(self._select_all)

    async def newest(self) -> Acquisition | None:
        """The acquisition created last that is not archived; ``None`` when there is none."""
        return await asyncio.to_thread(self._select_newest)

    async def interrupt_open(self) -> list[UUID]:
        """End each acquisition that never ended as interrupted: the station stopped during it. Give back their
        ids."""
        failure = Failure(
            code=AcquisitionIssueCode.ACQUISITION_INTERRUPTED, msg="The station stopped while the acquisition ran."
        )
        now = dt.datetime.now(tz=dt.UTC)
        ended: list[UUID] = []
        for acquisition in await self.list_all():
            if acquisition.result is None:
                await self.save(acquisition.ended("interrupted", now, [failure]))
                ended.append(acquisition.id)
        return ended

    async def write_log(self, acquisition_id: UUID, entries: Sequence[LogEntry]) -> None:
        """Write the acquisition's log lines as ``acquisition.log.jsonl`` with its record. A failure is logged."""
        acquisition = await self.get(acquisition_id)
        try:
            await asyncio.to_thread(write_acquisition_log, self._record_folder(acquisition), entries)
        except Exception:
            logger.exception("The log of acquisition %s could not be written next to its images", acquisition_id)

    def _record_folder(self, acquisition: Acquisition) -> Path | S3Path:
        """Where the acquisition's record files go on this computer: ``.voxel`` in its own folder."""
        return self._resolve_root(acquisition.storage) / acquisition.folder.as_posix() / RECORD_FOLDER

    async def _write_file(self, acquisition: Acquisition) -> None:
        try:
            await asyncio.to_thread(write_acquisition_json, self._record_folder(acquisition), acquisition)
        except Exception:
            logger.exception(
                "acquisition.json of %s (revision %d) could not be written; the next save writes it again",
                acquisition.id,
                acquisition.revision,
            )

    def _upsert(self, acquisition: Acquisition) -> bool:
        created_at = int(acquisition.created_at.timestamp() * 1_000_000)
        with self._database.transaction() as connection:
            change = next_change(connection)
            cursor = connection.execute(
                _SAVE,
                (
                    str(acquisition.id),
                    acquisition.revision,
                    acquisition.instrument,
                    acquisition.status.value,
                    created_at,
                    json.dumps(acquisition.for_readers()),
                    json.dumps(acquisition.summary()),
                    change,
                ),
            )
            return cursor.rowcount == 1

    def _select(self, acquisition_id: UUID) -> Acquisition | None:
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT acquisition_json FROM acquisitions WHERE id = ? AND archived_at IS NULL",
                (str(acquisition_id),),
            ).fetchone()
            return None if row is None else Acquisition.from_readers(json.loads(row["acquisition_json"]))
        finally:
            connection.close()

    def _select_newest(self) -> Acquisition | None:
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT acquisition_json FROM acquisitions WHERE archived_at IS NULL ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            return None if row is None else Acquisition.from_readers(json.loads(row["acquisition_json"]))
        finally:
            connection.close()

    def _select_all(self) -> list[Acquisition]:
        connection = self._database.connect()
        try:
            rows = connection.execute(
                "SELECT acquisition_json FROM acquisitions WHERE archived_at IS NULL ORDER BY created_at DESC"
            ).fetchall()
            return [Acquisition.from_readers(json.loads(row["acquisition_json"])) for row in rows]
        finally:
            connection.close()


ACQUISITIONS_SQL = """
CREATE TABLE acquisitions (
    id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    instrument TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    archived_at INTEGER,
    acquisition_json TEXT NOT NULL,
    log_start_seq INTEGER,
    log_end_seq INTEGER,
    summary_json TEXT NOT NULL DEFAULT '{}',
    change_seq INTEGER NOT NULL,
    CHECK (log_start_seq IS NULL OR log_start_seq >= 0),
    CHECK (log_end_seq IS NULL OR log_start_seq IS NOT NULL),
    CHECK (log_end_seq IS NULL OR log_end_seq >= log_start_seq)
) STRICT;
CREATE UNIQUE INDEX acquisitions_change_seq ON acquisitions(change_seq);
-- The list of acquisitions: indexes that end in the id, so a page can start after the last row of the one before
-- (created time, then id).
CREATE INDEX acquisitions_created
    ON acquisitions(created_at DESC, id DESC) WHERE archived_at IS NULL;
CREATE INDEX acquisitions_status_created
    ON acquisitions(status, created_at DESC, id DESC) WHERE archived_at IS NULL;
CREATE INDEX acquisitions_instrument_created
    ON acquisitions(instrument, created_at DESC, id DESC) WHERE archived_at IS NULL;
CREATE INDEX acquisitions_instrument_status_created
    ON acquisitions(instrument, status, created_at DESC, id DESC) WHERE archived_at IS NULL;
"""
"""The table of acquisitions, and its indexes for the lists."""


__all__ = ["ACQUISITIONS_SQL", "AcquisitionStore"]
