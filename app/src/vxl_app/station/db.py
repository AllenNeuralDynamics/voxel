"""Station database format, table access and replicas. Safe on a Hub without the instrument runtime."""

import asyncio
import datetime as dt
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, JsonValue, TypeAdapter
from vxlib.domain.acquisition import Acquisition, AcquisitionNotFoundError, AcquisitionStatus
from vxlib.issues import ErrorInfo
from vxlib.schema import FrozenModel
from vxlib.sqlite import Database, DatabaseReader, DatabaseSchema

from vxl_app.db.base import OPERATIONS_SQL, RECORDS, REPLICATION_SQL, Records, change_triggers, now
from vxl_app.db.replication import ReplicatedTable, ReplicatedTables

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
    summary_json TEXT NOT NULL,
    change_seq INTEGER NOT NULL DEFAULT 0,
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


LOGS_SQL = """
CREATE TABLE logs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    emitted_at INTEGER NOT NULL,
    recorded_at INTEGER NOT NULL,
    level INTEGER NOT NULL CHECK (level >= 0),
    logger TEXT NOT NULL CHECK (length(logger) > 0),
    message TEXT NOT NULL,
    node_id TEXT,
    attributes_json TEXT NOT NULL DEFAULT '{}',
    cause_json TEXT NOT NULL DEFAULT '[]',
    detail TEXT
) STRICT;
CREATE INDEX logs_recorded_at ON logs(recorded_at);
CREATE INDEX logs_level_seq ON logs(level, seq);
CREATE INDEX logs_node_seq ON logs(node_id, seq) WHERE node_id IS NOT NULL;
"""
"""The table of log lines."""


INSTRUMENTS_SQL = """
-- 1 row per instrument that the station has: its name and model, for the acquisitions that name its id. When the
-- station starts or opens an instrument, it archives each instrument that is not in its instruments folder any more.
CREATE TABLE instruments (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    model TEXT,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
"""
"""The table of the station's instruments."""


RECORDS_SCHEMA = DatabaseSchema(
    application_id=0x56584C53,  # ASCII "VXLS"
    sql=REPLICATION_SQL
    + ACQUISITIONS_SQL
    + LOGS_SQL
    + OPERATIONS_SQL
    + INSTRUMENTS_SQL
    + change_triggers("acquisitions", "operations", "instruments"),
)


def open_records(path: Path | str, *, timeout_s: float = 5.0) -> Database:
    """Open the records file at ``path``. Close it after use."""
    return Database(path, RECORDS_SCHEMA, timeout_s=timeout_s)


STATION_RECORD_TABLES = ReplicatedTables(
    ReplicatedTable("instruments"),
    ReplicatedTable("operations", key=("seq",)),
    ReplicatedTable("acquisitions"),
    ReplicatedTable("logs", key=("seq",), counter="seq"),
)
"""The tables that the hub replicates from each station's records. A log line never changes, so its own ``seq`` orders
it."""


class StationReplicas:
    """The replicas under ``stations`` (the ``stations/`` folder of the Voxel home): ``<id>/records.sqlite3`` each.
    The station ``local_id`` runs on this computer, when there is one, and writes that file itself: the hub only reads
    it, and never replicates it."""

    def __init__(self, stations: Path, local_id: str | None) -> None:
        self.stations = stations
        self.local_id = local_id

    def path(self, station_id: str) -> Path:
        """Path to a Station database, even before the first replication."""
        return self.stations / station_id / RECORDS

    async def cursors(self, station_id: str) -> tuple[str, dict[str, int]] | None:
        """Read the replica's source and progress. The local Station has no replica."""
        if station_id == self.local_id:
            return None

        def read() -> tuple[str, dict[str, int]] | None:
            path = self.path(station_id)
            if not path.exists():
                return None
            with open_records(path) as database:
                return STATION_RECORD_TABLES.replicated(database)

        return await asyncio.to_thread(read)

    async def write_page(self, station_id: str, source_id: str, table: str, items: list[dict[str, Any]]) -> None:
        """Commit a page and its cursor together. Only the Station writes its local file."""
        if station_id == self.local_id:
            raise ValueError(f"station {station_id} runs on this computer: the hub never writes its records")

        def write() -> None:
            with open_records(self.path(station_id)) as database, database.transaction():
                STATION_RECORD_TABLES.write_page(database, source_id, table, items)

        await asyncio.to_thread(write)


class LogEntry(FrozenModel):
    """1 log line, with its place ``seq`` in the log."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    seq: int = Field(ge=1)
    emitted_at: AwareDatetime
    recorded_at: AwareDatetime
    level: int = Field(ge=0)
    logger: str = Field(min_length=1)
    message: str
    node_id: str | None = Field(default=None, min_length=1)
    attributes: dict[str, JsonValue] = Field(default_factory=dict)
    cause: tuple[ErrorInfo, ...] = ()
    """The chain of the error that the line logs, as an :class:`~vxlib.issues.Issue` has it; empty for none."""
    detail: str | None = None
    """Traceback with a final notice if the Station truncated it."""


_ATTRIBUTES = TypeAdapter(dict[str, JsonValue])
_CAUSE = TypeAdapter(tuple[ErrorInfo, ...])


_MAX_LINES = 10_000
"""The most lines that 1 read of the log gives."""


def _unix_time_us(value: dt.datetime) -> int:
    """An aware time as whole microseconds since the Unix epoch."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return int(value.timestamp() * 1_000_000)


# === The log ===


@dataclass(frozen=True)
class NewLogEntry:
    """1 line to store in the log: a :class:`LogEntry` without its place and the time it was stored."""

    emitted_at: dt.datetime
    level: int
    logger: str
    message: str
    node_id: str | None = None
    attributes: dict[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    cause: tuple[ErrorInfo, ...] = ()
    detail: str | None = None


_ADD_LINE = (
    "INSERT INTO logs (emitted_at, recorded_at, level, logger, message, node_id, attributes_json, cause_json, detail) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *"
)


_LINES = (
    "SELECT * FROM logs WHERE seq > ? AND (? IS NULL OR seq <= ?) AND (? IS NULL OR level >= ?) "
    "AND (? IS NULL OR node_id = ?) ORDER BY seq LIMIT ?"
)


_SET_WINDOW = {
    "log_start_seq": "UPDATE acquisitions SET log_start_seq = ? WHERE id = ?",
    "log_end_seq": "UPDATE acquisitions SET log_end_seq = ? WHERE id = ?",
}


class Logs:
    """The lines that the station logged, each with its place ``seq``. An acquisition's log window is the lines after
    the place where it started, through the place where it ended."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, line: NewLogEntry) -> LogEntry:
        """Store 1 line, and give it with its place."""
        row = (
            _unix_time_us(line.emitted_at),
            _unix_time_us(dt.datetime.now(tz=dt.UTC)),
            line.level,
            line.logger,
            line.message,
            line.node_id,
            json.dumps(line.attributes, separators=(",", ":")),
            _CAUSE.dump_json(line.cause).decode(),
            line.detail,
        )
        return _entry(self._db.execute_returning(dict[str, Any], _ADD_LINE, row)[0])

    async def last_stored(self) -> int:
        return await self._db.read(self.last)

    def last(self) -> int:
        """The place of the newest line; 0 when there is none."""
        return self._db.scalar(int, "SELECT COALESCE(MAX(seq), 0) AS seq FROM logs")

    def after(
        self,
        seq: int = 0,
        *,
        through: int | None = None,
        minimum_level: int | None = None,
        node_id: str | None = None,
        limit: int = _MAX_LINES,
    ) -> list[LogEntry]:
        """The lines after place ``seq`` and through place ``through``, oldest first: at most ``limit`` of them."""
        if not 1 <= limit <= _MAX_LINES:
            raise ValueError(f"limit must be between 1 and {_MAX_LINES}")
        return read_log_entries(self._db, seq, through, limit, minimum_level, node_id)

    def newest(self, limit: int = 500) -> list[LogEntry]:
        """The newest ``limit`` lines, oldest first."""
        rows = self._db.query(dict[str, Any], "SELECT * FROM logs ORDER BY seq DESC LIMIT ?", (limit,))
        return [_entry(row) for row in reversed(rows)]

    def open_window(self, acquisition_id: UUID, seq: int) -> int:
        """Start the log window of the acquisition after place ``seq``, and give where it starts. A window that started
        already keeps its start."""
        return self._set_window(acquisition_id, "log_start_seq", seq)

    def close_window(self, acquisition_id: UUID, seq: int) -> int:
        """End the log window of the acquisition at place ``seq``, and give where it ends. A window that ended already
        keeps its end. Raise :class:`RuntimeError` for a window that never started."""
        return self._set_window(acquisition_id, "log_end_seq", seq)

    def close_interrupted(self, acquisition_id: UUID) -> None:
        """Bound the interrupted run before the new Station starts logging."""
        self._db.execute(
            "UPDATE acquisitions SET log_end_seq = COALESCE((SELECT MAX(seq) FROM logs), log_start_seq) "
            "WHERE id = ? AND log_start_seq IS NOT NULL AND log_end_seq IS NULL",
            (str(acquisition_id),),
        )

    def of_acquisition(
        self,
        acquisition_id: UUID,
        *,
        after: int = 0,
        minimum_level: int | None = None,
        node_id: str | None = None,
        limit: int = _MAX_LINES,
    ) -> list[LogEntry]:
        """The lines of the acquisition's log window after place ``after``, oldest first. A window that did not end goes
        through the newest line; a window that never started has none."""
        start, end = self._window(acquisition_id)
        if start is None:
            return []
        return self.after(max(after, start), through=end, minimum_level=minimum_level, node_id=node_id, limit=limit)

    def _window(self, acquisition_id: UUID) -> tuple[int | None, int | None]:
        window = read_log_window(self._db, str(acquisition_id), include_archived=True)
        if window is None:
            raise AcquisitionNotFoundError(f"No acquisition '{acquisition_id}'")
        return window

    def _set_window(self, acquisition_id: UUID, column: Literal["log_start_seq", "log_end_seq"], seq: int) -> int:
        start, end = self._window(acquisition_id)
        current = start if column == "log_start_seq" else end
        if current is not None:
            return current
        if column == "log_end_seq" and start is None:
            raise RuntimeError("An acquisition's log window cannot end before it starts.")
        self._db.execute(_SET_WINDOW[column], (seq, str(acquisition_id)))
        return seq


def read_log_window(
    database: DatabaseReader, acquisition_id: str, *, include_archived: bool = False
) -> tuple[int | None, int | None] | None:
    rows = database.query(
        dict[str, Any],
        "SELECT log_start_seq, log_end_seq FROM acquisitions WHERE id = ? AND (? OR archived_at IS NULL)",
        (acquisition_id, include_archived),
    )
    return (rows[0]["log_start_seq"], rows[0]["log_end_seq"]) if rows else None


def read_log_entries(
    database: DatabaseReader,
    after: int,
    through: int | None,
    limit: int,
    minimum_level: int | None = None,
    node_id: str | None = None,
) -> list[LogEntry]:
    params = (after, through, through, minimum_level, minimum_level, node_id, node_id, limit)
    return [_entry(row) for row in database.query(dict[str, Any], _LINES, params)]


def _entry(row: dict[str, Any]) -> LogEntry:
    return LogEntry(
        seq=row["seq"],
        emitted_at=dt.datetime.fromtimestamp(row["emitted_at"] / 1_000_000, tz=dt.UTC),
        recorded_at=dt.datetime.fromtimestamp(row["recorded_at"] / 1_000_000, tz=dt.UTC),
        level=row["level"],
        logger=row["logger"],
        message=row["message"],
        node_id=row["node_id"],
        attributes=_ATTRIBUTES.validate_json(row["attributes_json"]),
        cause=_CAUSE.validate_json(row["cause_json"]),
        detail=row["detail"],
    )


# === Acquisitions ===


_SAVE = (
    "INSERT INTO acquisitions "
    "(id, revision, instrument, status, created_at, acquisition_json, summary_json) "
    "VALUES (?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (id) DO UPDATE SET revision = excluded.revision, status = excluded.status, "
    "acquisition_json = excluded.acquisition_json, "
    "summary_json = excluded.summary_json "
    "WHERE excluded.revision > acquisitions.revision AND acquisitions.archived_at IS NULL "
    "AND acquisitions.status IN ('preparing','running')"
)


_GET = "SELECT acquisition_json FROM acquisitions WHERE id = ? AND archived_at IS NULL"


_LISTED = "SELECT acquisition_json FROM acquisitions WHERE archived_at IS NULL ORDER BY created_at DESC"


_NEWEST = "SELECT acquisition_json FROM acquisitions WHERE archived_at IS NULL ORDER BY created_at DESC LIMIT 1"


_UNENDED = (
    "SELECT acquisition_json FROM acquisitions WHERE archived_at IS NULL AND status IN (?, ?) ORDER BY created_at DESC"
)


class InstrumentEntry(FrozenModel):
    """1 instrument of the station, as its records keep it. ``model`` is the lab's label of its model, if it has one."""

    id: str
    name: str
    model: str | None


_FOUND_INSTRUMENT = (
    "INSERT INTO instruments (id, name, model) VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
    "name = excluded.name, model = excluded.model, archived_at = NULL "
    "WHERE (instruments.name, instruments.model, instruments.archived_at) IS NOT (excluded.name, excluded.model, NULL)"
)
_ARCHIVE_INSTRUMENTS = (
    "UPDATE instruments SET archived_at = ? WHERE archived_at IS NULL AND id NOT IN (SELECT value FROM json_each(?)) "
    "AND name NOT IN (SELECT value FROM json_each(?))"
)


class Instruments:
    """The instruments of the station, by ID: the name and model that its acquisitions show. An instrument that is
    gone stays, archived, so its acquisitions keep its name."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def save(self, instrument: InstrumentEntry) -> None:
        """Record one instrument without changing the other installations."""
        self._db.execute(_FOUND_INSTRUMENT, (instrument.id, instrument.name, instrument.model))

    def found(self, instruments: Sequence[InstrumentEntry], unread: Sequence[str]) -> None:
        """The station has ``instruments`` now, and the instruments named ``unread``, whose rig file does not read:
        store each of ``instruments``, keep those of ``unread`` as they are, and archive the others. A row that does not
        change keeps its place in the changes."""
        for each in instruments:
            self.save(each)
        ids = json.dumps([each.id for each in instruments])
        self._db.execute(_ARCHIVE_INSTRUMENTS, (now(), ids, json.dumps(list(unread))))


class Acquisitions:
    """The acquisitions of the station, each at its newest revision with a searchable summary."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def save(self, acquisition: Acquisition) -> bool:
        """Store a revision. Give back false, and store nothing, for a revision that the records have already or an
        archived acquisition."""
        row = (
            str(acquisition.id),
            acquisition.revision,
            acquisition.instrument,
            acquisition.status.value,
            _unix_time_us(acquisition.created_at),
            acquisition.model_dump_json(by_alias=True),
            json.dumps(acquisition.summary()),
        )
        return self._db.execute(_SAVE, row) == 1

    def get(self, acquisition_id: UUID) -> Acquisition:
        """Raise :class:`AcquisitionNotFoundError` for an unknown or archived acquisition."""
        found = self._rows(_GET, (str(acquisition_id),))
        if not found:
            raise AcquisitionNotFoundError(f"No acquisition '{acquisition_id}'")
        return found[0]

    def listed(self) -> list[Acquisition]:
        """Every acquisition that is not archived, newest first."""
        return self._rows(_LISTED)

    def newest(self) -> Acquisition | None:
        """The acquisition created last that is not archived; ``None`` when there is none."""
        return next(iter(self._rows(_NEWEST)), None)

    def unended(self) -> list[Acquisition]:
        """Every acquisition that is not archived and has not ended, newest first."""
        return self._rows(_UNENDED, (AcquisitionStatus.PREPARING.value, AcquisitionStatus.RUNNING.value))

    def _rows(self, sql: str, params: tuple[str, ...] = ()) -> list[Acquisition]:
        rows = self._db.query(dict[str, Any], sql, params)
        return [Acquisition.model_validate_json(row["acquisition_json"]) for row in rows]


class StationDatabase(Records):
    """The Station writer. Opening the database alone leaves active runs untouched."""

    def __init__(self, path: Path | str) -> None:
        super().__init__(open_records(path))
        self.instruments = Instruments(self.database)
        self.acquisitions = Acquisitions(self.database)
        self.logs = Logs(self.database)

    @property
    def path(self) -> Path:
        return self.database.path
