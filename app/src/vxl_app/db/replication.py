"""Exchange pages of changed rows between each database and its replicas."""

import asyncio
import json
import logging
import sqlite3
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field, JsonValue
from vxlib.schema import FrozenModel, StreamCursor
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import database_id

logger = logging.getLogger(__name__)


type StationTable = Literal[
    "instruments",
    "operations",
    "acquisitions",
    "logs",
]
"""The tables of a station's records that its hub replicates."""


type HubTable = Literal[
    "people",
    "person_merges",
    "metadata_schemas",
    "types",
    "type_versions",
    "folder_layouts",
    "samples",
    "samples_history",
    "sample_parents",
    "station_procedure_types",
    "procedures",
    "procedures_history",
    "procedure_samples",
    "acquisitions",
    "locations",
    "procedure_acquisitions",
    "stores",
    "store_roots",
]
"""The tables of a hub's records that each of its stations replicates."""


type TableName = StationTable | HubTable
"""The name of a replicated table."""


type TableCursors = dict[TableName, StreamCursor]
"""Where each table of a database is: its last counter. The stream of each is the database id, so a new database
starts again."""


class PageRequest(FrozenModel):
    """Asks for the rows of ``table`` after the counter ``after_seq``, at most ``limit`` of them."""

    kind: Literal["page_request"] = "page_request"
    table: TableName
    after_seq: int = Field(ge=0)
    limit: int = Field(gt=0)


class Page(FrozenModel):
    """1 page of a table of records, in the order of its counter. ``next_after_seq`` is the ``after_seq`` of the next
    page, ``None`` once no row is left."""

    kind: Literal["page"] = "page"
    table: TableName
    items: list[JsonValue]
    next_after_seq: int | None


@dataclass(frozen=True)
class ReplicatedTable:
    """A table that is kept on 2 sides: ``name``, ``key``, the columns that name a row, and ``counter``, the column
    that orders the changes. :func:`~vxl_app.db.base.change_triggers` assigns a new ``change_seq`` on each change.
    Immutable rows such as log lines use their own key for ordering."""

    name: TableName
    key: tuple[str, ...] = ("id",)
    counter: str = "change_seq"

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError(f"{self.name} needs at least 1 key column")
        for word in (self.name, *self.key, self.counter):
            if not word.isidentifier():  # these words go into SQL text as they are
                raise ValueError(f"{word!r} is not a table or column name")


PAGE_ROWS = 500
"""The most rows that 1 side asks for in 1 page. A page also stops at about :data:`PAGE_BYTES`."""


PAGE_BYTES = 256 * 1024
"""About the most that 1 page of records holds, so a page never holds up a message behind it for long."""


class ReplicatedTables:
    """The tables of 1 kind of records file that another file replicates, parents before children. The file that has
    them gives pages of each (:meth:`cursors`, :meth:`page`); a replica writes each page (:meth:`replicated`,
    :meth:`write_page`). An item of a page is 1 row as stored, column by column, so a replica writes it back as it
    is."""

    def __init__(self, *tables: ReplicatedTable) -> None:
        self._tables: dict[str, ReplicatedTable] = {table.name: table for table in tables}

    def __iter__(self) -> Iterator[ReplicatedTable]:
        return iter(self._tables.values())

    def cursors(self, database: DatabaseReader) -> TableCursors:
        """Where each table of ``database`` is now: its largest counter, 0 when it has no row."""
        with database.snapshot():
            source = database_id(database)
            # SQL text: names from ReplicatedTable, which checks them
            largest = "SELECT coalesce(max({counter}), 0) FROM {name}"
            return {
                table.name: StreamCursor(stream_id=source, seq=database.scalar(int, largest.format_map(vars(table))))
                for table in self
            }

    def page(self, database: DatabaseReader, request: PageRequest) -> Page:
        """The rows of ``database`` that ``request`` asks for, in the order of the table's counter. A page holds at
        most ``limit`` rows and about :data:`PAGE_BYTES`, but always 1 row when 1 is left. A table that is not 1 of
        these has no rows."""
        if (table := self._tables.get(request.table)) is None:
            return Page(table=request.table, items=[], next_after_seq=None)
        rows = database.query(
            dict[str, Any],
            # SQL text: names from ReplicatedTable, which checks them
            f"SELECT * FROM {table.name} WHERE {table.counter} > ? ORDER BY {table.counter} LIMIT ?",  # noqa: S608
            (request.after_seq, request.limit + 1),
        )
        items: list[JsonValue] = []
        size = 0
        for row in rows[: request.limit]:
            size += len(json.dumps(row))
            if items and size > PAGE_BYTES:
                break
            items.append(row)
        after = rows[len(items) - 1][table.counter] if len(rows) > len(items) else None
        return Page(table=request.table, items=items, next_after_seq=after)

    def replicated(self, database: DatabaseReader) -> tuple[str, dict[str, int]]:
        """The id of the file that the replica ``database`` has, and where the replica is in each table: 0 for a
        table that it has not replicated."""
        source = database_id(database)
        sql = "SELECT table_name, seq FROM replica_cursors WHERE source_id = ?"
        found = {row["table_name"]: row["seq"] for row in database.query(dict[str, Any], sql, (source,))}
        return source, {name: int(found.get(name, 0)) for name in self._tables}

    def write_page(self, database: Database, source_id: str, table: str, rows: Sequence[dict[str, Any]]) -> None:
        """Write 1 page of ``table`` of the file ``source_id`` into the replica ``database``, by each row's key, and
        move the replica's cursor; inside the caller's transaction. Rows of another file start the replica again. A
        row is updated in place, never deleted and made again, so the rows that point to it stay valid; a row that the
        replica has at the same change stays as it is. Raises :class:`ValueError` for an unknown table or column."""
        if (replicated := self._tables.get(table)) is None:
            raise ValueError(f"no table {table} in this replica")
        if database_id(database) != source_id:
            for each in self:
                database.execute(f"DELETE FROM {each.name}")  # noqa: S608  # SQL text: a name checked by ReplicatedTable
            database.execute("DELETE FROM replica_cursors")
            database.execute("UPDATE identity SET database_id = ?", (source_id,))
        if not rows:
            return
        columns = list(rows[0])
        known = {row["name"] for row in database.query(dict[str, Any], f"PRAGMA table_info({replicated.name})")}
        if unknown := [column for column in columns if column not in known]:
            raise ValueError(f"{replicated.name} has no column {unknown[0]}")
        name, counter = replicated.name, replicated.counter
        update = ", ".join(f"{column} = excluded.{column}" for column in columns if column not in replicated.key)
        changed = f" WHERE excluded.{counter} <> {name}.{counter}" if counter not in replicated.key else ""
        database.execute_many(
            # SQL text: table names checked by ReplicatedTable; columns checked above
            f"INSERT INTO {name} ({', '.join(columns)}) VALUES ({', '.join(f':{column}' for column in columns)}) "  # noqa: S608
            f"ON CONFLICT ({', '.join(replicated.key)}) DO {f'UPDATE SET {update}{changed}' if update else 'NOTHING'}",
            rows,
        )
        database.execute(
            "INSERT INTO replica_cursors (source_id, table_name, seq) VALUES (?, ?, ?) "
            "ON CONFLICT (source_id, table_name) DO UPDATE SET seq = excluded.seq",
            (source_id, name, max(int(row[counter]) for row in rows)),
        )


class Replicator:
    """Pull changed pages into one replica until cancelled.

    The caller supplies the page transport and local read/write operations. Publishing a
    new cursor during a transfer schedules another pass after the current one finishes.
    """

    def __init__(
        self,
        name: str,
        ask: Callable[[PageRequest], Awaitable[Page]],
        kept: Callable[[], Awaitable[tuple[str, dict[str, int]] | None]],
        write: Callable[[str, str, list[dict[str, Any]]], Awaitable[None]],
        records: TableCursors,
    ) -> None:
        self._name = name
        self._ask = ask
        self._kept = kept
        self._write = write
        self._records = records
        self._changed = asyncio.Event()

    def moved(self, records: TableCursors) -> None:
        """The other side's records moved on to ``records``."""
        self._records = records
        self._changed.set()

    async def run(self) -> None:
        """Replicate until cancelled."""
        while True:
            self._changed.clear()
            try:
                await self._catch_up()
            except (OSError, ValueError, sqlite3.Error) as error:  # TimeoutError is an OSError
                logger.warning("The replica of %s is behind: %r", self._name, error)
            else:
                await self._changed.wait()
                continue
            await asyncio.sleep(1)

    async def _catch_up(self) -> None:
        kept = await self._kept()
        for table, cursor in self._records.items():
            after = kept[1].get(table, 0) if kept is not None and kept[0] == cursor.stream_id else 0
            while after < cursor.seq:
                page = await self._ask(PageRequest(table=table, after_seq=after, limit=PAGE_ROWS))
                await self._write(cursor.stream_id, table, [item for item in page.items if isinstance(item, dict)])
                if page.next_after_seq is None:
                    break
                after = page.next_after_seq
