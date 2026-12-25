"""Database identity, change tracking and operation journals shared by Station and Hub."""

import time
from collections.abc import Callable

from pydantic import JsonValue
from vxlib.domain.metadata import Operator
from vxlib.reactivity import Cell, Readable
from vxlib.schema import FrozenModel
from vxlib.sqlite import Database, DatabaseReader

RECORDS = "records.sqlite3"

REPLICATION_SQL = """
CREATE TABLE identity (
    database_id TEXT PRIMARY KEY
) STRICT;
INSERT INTO identity (database_id) VALUES (new_id());
CREATE TABLE counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL CHECK (value >= 0)
) STRICT;
INSERT INTO counters (name, value) VALUES ('changes', 0);
CREATE TABLE replica_cursors (
    source_id TEXT NOT NULL,
    table_name TEXT NOT NULL,
    seq INTEGER NOT NULL CHECK (seq >= 0),
    PRIMARY KEY (source_id, table_name)
) STRICT;
"""
"""The tables of a file with replicated tables: ``identity`` (its database id), ``counters`` (``changes``, which
:func:`change_triggers` moves on), and ``replica_cursors``: for each replicated table of another file, the last number
of that file that this one has."""


def database_id(database: DatabaseReader) -> str:
    """The id that ``database`` was given when it was made. A replica of it elsewhere has the same id."""
    return database.scalar(str, "SELECT database_id FROM identity")


def change_triggers(*tables: str) -> str:
    """The SQL that gives each row of ``tables`` that is added or changed the next number of the change counter, in
    its ``change_seq``. A row is added with ``change_seq`` 0 (the column's default), and SQLite gives it its number
    right after. A row written with its own number, such as a replica's row, keeps it."""
    stamp = """
    UPDATE counters SET value = value + 1 WHERE name = 'changes';
    UPDATE {table} SET change_seq = (SELECT value FROM counters WHERE name = 'changes') WHERE rowid = NEW.rowid;
END;"""
    return "".join(
        f"CREATE TRIGGER {table}_added AFTER INSERT ON {table} WHEN NEW.change_seq = 0 BEGIN{body}\n"
        f"CREATE TRIGGER {table}_changed AFTER UPDATE ON {table} WHEN NEW.change_seq = OLD.change_seq BEGIN{body}\n"
        for table in tables
        for body in [stamp.format(table=table)]
    )


def now() -> int:
    """Now, as the records files keep times: UTC microseconds since 1970."""
    return time.time_ns() // 1_000


OPERATIONS_SQL = """
-- 1 row per operation: written when it starts, and again when it ends. request_id is the Idempotency-Key that the
-- caller gave, so a repeat gets the first answer; station_id is the station whose outbox sent it, at the hub.
CREATE TABLE operations (
    seq INTEGER PRIMARY KEY,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    request_id TEXT UNIQUE,
    station_id TEXT,
    operator_id TEXT NOT NULL,
    operator_name TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    body TEXT,
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    status INTEGER,
    result TEXT
) STRICT;
"""
"""The journal of operations, the same in a station's records and in the hub's."""


class OperationEntry(FrozenModel):
    """1 operation of a records file's service: who asked, what, and how it ended. ``request_id`` is the caller's
    ``Idempotency-Key`` and ``station_id`` the station whose outbox sent it, each ``None`` when there is none.
    ``status`` and ``ended_at`` are ``None`` while it runs. ``result`` is the answer, ``None`` when it was empty or too
    large to keep. Times are UTC microseconds (:func:`now`)."""

    seq: int
    request_id: str | None
    station_id: str | None
    operator_id: str
    operator_name: str
    method: str
    path: str
    body: JsonValue
    started_at: int
    ended_at: int | None
    status: int | None
    result: JsonValue


class _OperationStart(FrozenModel):
    request_id: str | None
    station_id: str | None
    operator_id: str
    operator_name: str
    method: str
    path: str
    body: JsonValue
    started_at: int


class _OperationEnd(FrozenModel):
    ended_at: int
    status: int
    result: JsonValue


class Operations:
    """The operations of a records file (:data:`OPERATIONS_SQL`): 1 row per operation, written when it starts and again
    when it ends. Each method is 1 change or 1 read, which the records file runs on its threads."""

    def __init__(self, database: Database) -> None:
        self._table = database.table("operations", OperationEntry, key="seq")
        self._since = now()

    def start(
        self,
        operator: Operator,
        method: str,
        path: str,
        body: JsonValue,
        request_id: str | None,
        station_id: str | None,
    ) -> int:
        """Keep the start of an operation, and give its ``seq``."""
        start = _OperationStart(
            request_id=request_id,
            station_id=station_id,
            operator_id=operator.id,
            operator_name=operator.name,
            method=method,
            path=path,
            body=body,
            started_at=now(),
        )
        return self._table.insert(start).seq

    def end(self, seq: int, status: int, result: JsonValue) -> None:
        """Keep the end of the operation ``seq``: its status and its answer."""
        self._table.update(seq, _OperationEnd(ended_at=now(), status=status, result=result))

    def answered(self, request_id: str) -> OperationEntry | None:
        """The ended operation with ``request_id``; ``None`` when there is none."""
        return self._table.first("request_id = ? AND ended_at IS NOT NULL", (request_id,))

    def unfinished(self) -> list[OperationEntry]:
        """Return operations that were still open when this process opened the journal."""
        return self._table.select("ended_at IS NULL AND started_at < ?", (self._since,), order_by="seq")


class RecordsReader:
    """1 records file, read only: a station's, a hub's, or a replica of a hub's. Each read runs on 1 snapshot of the
    file."""

    def __init__(self, database: Database) -> None:
        self.database = database
        self._changes = Cell[int](self._counter())

    @property
    def database_id(self) -> str:
        """The id given to this file when it was made. A replica has the id of the file that it replicates."""
        return database_id(self.database)

    @property
    def changes(self) -> Readable[int]:
        """The file's change counter: it moves on with every change, so a listener reads again."""
        return self._changes

    async def read[**P, T](self, read: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        """Run ``read(*args)`` on 1 snapshot of the file."""
        return await self.database.read(read, *args, **kwargs)

    def close(self) -> None:
        """Close the file. It waits for the changes asked for so far. Call it last, when no other call runs."""
        self.database.close()

    async def _changed(self) -> None:
        """Tell the listeners that the file changed."""
        await self._changes.set(await self.database.read(self._counter))

    def _counter(self) -> int:
        return self.database.scalar(int, "SELECT value FROM counters WHERE name = 'changes'")


class Records(RecordsReader):
    """1 records file that this process writes: a station's or a hub's. Its service keeps each operation in
    :attr:`operations`."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self.operations = Operations(database)

    async def write[**P, T](self, change: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        """Run ``change(*args)`` as 1 transaction on the file's writer thread, then tell the listeners."""
        try:
            return await self.database.write(change, *args, **kwargs)
        finally:
            await self._changed()
