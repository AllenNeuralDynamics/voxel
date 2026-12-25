"""Read acquisition history from a Station database or a local replica. Each query uses one snapshot."""

import datetime as dt
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from vxlib.domain.acquisition import Acquisition, AcquisitionStatus
from vxlib.issues import NotFoundError
from vxlib.schema import FrozenModel, StreamCursor
from vxlib.sqlite import DatabaseReader

from vxl_app.db.replication import Page, PageRequest, TableCursors
from vxl_app.station.db import RECORDS_SCHEMA, STATION_RECORD_TABLES, LogEntry, read_log_entries, read_log_window

type Cursor = tuple[str | int, str]

_MAX_SEQ = 2**62
"""Above every place in the log that the database can hold."""


_COUNTED = "SELECT count(*) FROM acquisitions WHERE "
_EACH = " IN (SELECT value FROM json_each(?))"
_LISTED = (
    "SELECT id, revision, instrument, status, created_at, summary_json, "
    "(SELECT name FROM instruments WHERE instruments.id = acquisitions.instrument) AS instrument_name, "
)


type AcquisitionSort = Literal["started", "run", "volumes", "duration"]

_STARTED = "micros(summary_json ->> '$.started_at')"
_SORTS: dict[AcquisitionSort, str] = {
    "started": f"coalesce({_STARTED},created_at)",
    "run": "fold(coalesce(nullif(summary_json ->> '$.name',''),nullif(basename(summary_json ->> '$.folder'),''),id))",
    "volumes": "summary_json ->> '$.completed'",
    "duration": f"coalesce(micros(summary_json ->> '$.ended_at'), CASE WHEN status='running' THEN ? END) - {_STARTED}",
}


class AcquisitionQuery(BaseModel):
    """Combine fields with AND, repeated choices within a field with OR. Time ranges exclude their upper bound."""

    model_config = ConfigDict(extra="forbid")
    station: list[str] = Field(default_factory=list)
    id: list[str] = Field(default_factory=list)
    instrument: list[str] = Field(default_factory=list)
    operator: list[str] = Field(default_factory=list)
    status: list[AcquisitionStatus] = Field(default_factory=list)
    sample: list[str] = Field(default_factory=list, description="Sample IDs or 'none' for runs without a sample.")
    started_from: AwareDatetime | None = None
    started_to: AwareDatetime | None = None
    created_from: AwareDatetime | None = None
    created_to: AwareDatetime | None = None
    q: str = Field("", description="Case-insensitive substring of the name, ID, folder or a task name.")
    sort: AcquisitionSort = Field(
        "started", description="Start time (creation before start), title, completed volumes or elapsed time."
    )
    desc: bool = True
    cursor: str | None = None
    limit: int = Field(100, ge=1, le=1000)

    def where(self) -> tuple[str, list[object]]:
        parts = ["archived_at IS NULL"]
        values: list[object] = []
        for column, choices in (
            ("id", self.id),
            ("instrument", self.instrument),
            ("status", self.status),
            ("summary_json ->> '$.operator_id'", self.operator),
        ):
            if choices:
                parts.append(column + _EACH)
                values.append(json.dumps(choices))
        if self.sample:
            match = (
                "EXISTS (SELECT 1 FROM json_each(summary_json,'$.samples') "
                "WHERE value ->> '$.id' IN (SELECT value FROM json_each(?)))"
            )
            if "none" in self.sample:
                match = "(" + match + " OR coalesce(json_array_length(summary_json,'$.samples'),0)=0)"
            parts.append(match)
            values.append(json.dumps(self.sample))
        if term := self.q.strip().casefold():
            parts.append(
                "(instr(fold(id), ?) OR instr(fold(summary_json ->> '$.name'), ?) "
                "OR instr(fold(summary_json ->> '$.folder'), ?) "
                "OR EXISTS (SELECT 1 FROM json_each(summary_json,'$.tasks') WHERE instr(fold(value), ?)))"
            )
            values.extend([term] * 4)
        for column, start, end in (
            ("created_at", self.created_from, self.created_to),
            (_STARTED, self.started_from, self.started_to),
        ):
            if start:
                parts.append(column + " >= ?")
                values.append(int(start.timestamp() * 1_000_000))
            if end:
                parts.append(column + " < ?")
                values.append(int(end.timestamp() * 1_000_000))
        return " AND ".join(parts), values


def load_json(text: str) -> Any:
    """Stored JSON, with ``None`` for each number that JSON cannot hold (NaN or an infinity)."""
    return json.loads(text, parse_constant=lambda _: None)


def _iso_time(micros: int) -> str:
    """A stored time as ISO 8601 in UTC, as the feed writes times."""
    moment = dt.datetime.fromtimestamp(micros / 1_000_000, tz=dt.UTC)
    return moment.isoformat().replace("+00:00", "Z")


class HistoryPage(NamedTuple):
    rows: list[dict[str, Any]]
    total: int


class AcquisitionProgress(FrozenModel):
    id: str
    revision: int
    completed: int


class AcquisitionChanges(NamedTuple):
    """Last published position and the one row whose progress can advance independently."""

    cursor: StreamCursor
    list_seq: int
    summary: dict[str, Any] | None = None
    progress: AcquisitionProgress | None = None


def _listed(database: DatabaseReader, query: AcquisitionQuery, before: Cursor | None, as_of: int) -> HistoryPage:
    where, values = query.where()
    total = database.scalar(int, _COUNTED + where, values)
    order = "DESC" if query.desc else "ASC"
    key = _SORTS[query.sort]
    if query.sort == "duration":
        # Use the same clock across Stations and pages. Unknown durations come last in either direction.
        key = "coalesce(" + key + ",?)"
        values = [as_of, -1 if query.desc else _MAX_SEQ, *values]
    sql = _LISTED + key + " AS sort_key FROM acquisitions WHERE " + where
    if before:
        sql += " AND (sort_key,id) " + ("<" if query.desc else ">") + " (?,?)"
        values.extend(before)
    sql += " ORDER BY sort_key " + order + ",id " + order + " LIMIT ?"
    rows = database.query(dict[str, Any], sql, (*values, query.limit + 1))
    for row in rows:
        row.update(load_json(row.pop("summary_json")))
        row["created_at"] = _iso_time(row["created_at"])
    return HistoryPage(rows, total)


class ListedInstrument(BaseModel):
    id: str
    name: str


class LogPage(FrozenModel):
    """A page of log entries returned by the HTTP API."""

    kind: Literal["page"]
    table: Literal["logs"]
    items: list[LogEntry]
    next_after_seq: int | None


class StationHistory(DatabaseReader):
    """Read a local Station or its replica, even while the Station is offline."""

    def __init__(self, path: Path) -> None:
        super().__init__(path.resolve(), RECORDS_SCHEMA)

    async def _read_or[T](self, query: Callable[[DatabaseReader], T], empty: T) -> T:
        """A new replica has no database file until the first sync."""
        try:
            return await self.read(query, self)
        except FileNotFoundError:
            return empty

    async def cursors(self) -> TableCursors:
        return await self._read_or(STATION_RECORD_TABLES.cursors, {})

    async def feed_records(self, previous: AcquisitionChanges | None) -> tuple[TableCursors, AcquisitionChanges | None]:
        """Read progress and replication positions in one snapshot, even when a replica is catching up."""

        def read(database: DatabaseReader) -> tuple[TableCursors, AcquisitionChanges]:
            cursors = STATION_RECORD_TABLES.cursors(database)
            cursor = cursors["acquisitions"]
            if previous and previous.cursor == cursor:
                return cursors, previous
            baseline = previous if previous and previous.cursor.stream_id == cursor.stream_id else None
            after = baseline.cursor.seq if baseline else 0
            # Only one changed row can be represented by the retained progress topic.
            rows = database.query(
                dict[str, Any],
                "SELECT id, revision, instrument, status, created_at, archived_at, summary_json "
                "FROM acquisitions WHERE change_seq > ? ORDER BY change_seq DESC LIMIT 2",
                (after,),
            )
            if not rows or rows[0]["archived_at"] is not None:
                return cursors, AcquisitionChanges(cursor, cursor.seq)
            row = rows[0]
            summary = load_json(row.pop("summary_json"))
            completed = summary.pop("completed", None)
            if completed is None:
                return cursors, AcquisitionChanges(cursor, cursor.seq)
            revision = row.pop("revision")
            row["summary"] = summary
            # A frame save advances the record cursor, but needn't republish the same volume count.
            list_seq = cursor.seq
            if baseline and len(rows) == 1 and row == baseline.summary:
                if baseline.progress and baseline.progress.completed == completed:
                    return cursors, baseline._replace(cursor=cursor)
                list_seq = baseline.list_seq
            progress = None
            if row["status"] == AcquisitionStatus.RUNNING:
                progress = AcquisitionProgress(id=row["id"], revision=revision, completed=completed)
            return cursors, AcquisitionChanges(cursor, list_seq, row, progress)

        return await self._read_or(read, ({}, None))

    async def replication_page(self, request: PageRequest) -> Page:
        return await self.read(STATION_RECORD_TABLES.page, self, request)

    async def instruments(self) -> list[ListedInstrument]:
        """Include archived instruments referenced by older acquisitions."""
        sql = "SELECT id, name FROM instruments ORDER BY name, id"
        return await self._read_or(lambda database: database.query(ListedInstrument, sql), [])

    def _open(self) -> sqlite3.Connection:
        conn = super()._open()
        # SQLite lower() only folds ASCII and julianday() rounds sub-millisecond timestamps.
        conn.create_function("fold", 1, lambda value: (value or "").casefold(), deterministic=True)
        conn.create_function("basename", 1, lambda value: (value or "").rsplit("/", 1)[-1], deterministic=True)
        conn.create_function(
            "micros",
            1,
            lambda value: int(dt.datetime.fromisoformat(value).timestamp() * 1_000_000) if value else None,
            deterministic=True,
        )
        return conn

    async def acquisitions(self, query: AcquisitionQuery, before: Cursor | None, as_of: int) -> HistoryPage:
        return await self._read_or(lambda database: _listed(database, query, before, as_of), HistoryPage([], 0))

    async def acquisition(self, acquisition_id: str) -> dict[str, Any] | None:
        rows = await self.read(
            self.query,
            dict[str, Any],
            "SELECT acquisition_json, revision, "
            "(SELECT name FROM instruments WHERE instruments.id = acquisitions.instrument) AS instrument_name "
            "FROM acquisitions WHERE id = ? AND archived_at IS NULL",
            (acquisition_id,),
        )
        return rows[0] if rows else None

    async def changed_acquisitions(self, after: int) -> list[tuple[int, Acquisition]]:
        def read() -> list[tuple[int, Acquisition]]:
            rows = self.query(
                dict[str, Any],
                "SELECT change_seq, acquisition_json FROM acquisitions "
                "WHERE change_seq > ? ORDER BY change_seq LIMIT 32",
                (after,),
            )
            return [(row["change_seq"], Acquisition.model_validate_json(row["acquisition_json"])) for row in rows]

        return await self.read(read)

    async def task_metadata(self, acquisition_id: str, task_id: str) -> dict[str, Any]:
        """Read the frozen task only on a procedure detail request."""

        def read(database: DatabaseReader) -> dict[str, Any] | None:
            rows = database.query(
                dict[str, str],
                """SELECT coalesce(task.value ->> '$.metadata','{}') AS metadata
                   FROM acquisitions AS a, json_each(a.acquisition_json, '$.instrument_state.plan') AS task
                   WHERE a.id=? AND task.value ->> '$.id'=?""",
                (acquisition_id, task_id),
            )
            return json.loads(rows[0]["metadata"]) if rows else None

        data = await self._read_or(read, None)
        if data is None:
            raise NotFoundError("The recorded imaging task is unavailable here.")
        return data

    async def log_page(self, after: int, limit: int, acquisition_id: str | None = None) -> LogPage | None:
        return await self.read(self._log_page, after, limit, acquisition_id)

    def _log_page(self, after: int, limit: int, acquisition_id: str | None = None) -> LogPage | None:
        through = _MAX_SEQ
        if acquisition_id is not None:
            window = read_log_window(self, acquisition_id)
            if window is None:
                return None
            start, end = window
            if start is None:
                return LogPage(kind="page", table="logs", items=[], next_after_seq=None)
            after = max(after, start)
            if end is not None:
                through = end
        entries = read_log_entries(self, after, through, limit + 1)
        return LogPage(
            kind="page",
            table="logs",
            items=entries[:limit],
            next_after_seq=entries[limit - 1].seq if len(entries) > limit else None,
        )
