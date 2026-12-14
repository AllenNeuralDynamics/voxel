"""Replicated tables are kept on 2 sides: a station's records, which the lab copies, and the lab's records, which each
station on another computer copies. A file with replicated tables (:class:`ReplicatedTable`) also has
:data:`REPLICATION_SQL`: its database id, a change counter, and where each of its copies of another file is. A reader
asks for the rows after a number; a row that changes takes the next number. Nothing is deleted, so every change
reaches the copy. Times are UTC microseconds (:func:`now`)."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from vxlib.schema import new_id

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from vxl_core.files import Database


REPLICATION_SQL = """
CREATE TABLE identity (
    database_id TEXT PRIMARY KEY
) STRICT;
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
:func:`next_change` takes), and ``replica_cursors``: for each copied table of another file, the last number of that
file that this one has."""


@dataclass(frozen=True)
class ReplicatedTable:
    """A table that is kept on 2 sides: ``name``, ``key``, the columns that name a row, and ``counter``, the column
    that orders the changes. A row that changes takes a new ``change_seq``; a row that never changes, such as a log
    line, is ordered by its own key."""

    name: str
    key: tuple[str, ...] = ("id",)
    counter: str = "change_seq"

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError(f"{self.name} needs at least 1 key column")
        for word in (self.name, *self.key, self.counter):
            if not word.isidentifier():  # these words go into SQL text as they are
                raise ValueError(f"{word!r} is not a table or column name")


def identify(database: Database) -> Database:
    """Give ``database`` its database id when it is new, and give it back."""
    with database.transaction() as connection:
        connection.execute(
            "INSERT INTO identity (database_id) SELECT ? WHERE NOT EXISTS (SELECT 1 FROM identity)", (new_id(),)
        )
    return database


def database_id(connection: sqlite3.Connection) -> str:
    """The id that the file of ``connection`` was given when it was made. A copy of it elsewhere has the same id."""
    return str(connection.execute("SELECT database_id FROM identity").fetchone()[0])


def next_change(connection: sqlite3.Connection) -> int:
    """Take the next number of the change counter, inside the transaction of ``connection``."""
    return int(
        connection.execute("UPDATE counters SET value = value + 1 WHERE name = 'changes' RETURNING value").fetchone()[0]
    )


def source_cursors(connection: sqlite3.Connection, tables: Iterable[ReplicatedTable]) -> dict[str, int]:
    """Where each of ``tables`` is in this file: its largest counter, 0 when it has no row."""
    return {
        # SQL text: names from ReplicatedTable, which checks them
        table.name: int(connection.execute(f"SELECT coalesce(max({table.counter}), 0) FROM {table.name}").fetchone()[0])  # noqa: S608
        for table in tables
    }


def replica_cursors(
    connection: sqlite3.Connection, source_id: str, tables: Iterable[ReplicatedTable]
) -> dict[str, int]:
    """Where this file's copy of each of ``tables`` of the file ``source_id`` is: 0 for a table it has not copied."""
    found = dict(
        connection.execute("SELECT table_name, seq FROM replica_cursors WHERE source_id = ?", (source_id,)).fetchall()
    )
    return {table.name: int(found.get(table.name, 0)) for table in tables}


def move_replica_cursor(connection: sqlite3.Connection, source_id: str, table: ReplicatedTable, seq: int) -> None:
    """This file now has the rows of ``table`` of ``source_id`` up to ``seq``."""
    connection.execute(
        "INSERT INTO replica_cursors (source_id, table_name, seq) VALUES (?, ?, ?) "
        "ON CONFLICT (source_id, table_name) DO UPDATE SET seq = excluded.seq",
        (source_id, table.name, seq),
    )


def read_page(connection: sqlite3.Connection, table: ReplicatedTable, after: int, limit: int) -> list[dict[str, Any]]:
    """The rows of ``table`` whose counter is after ``after``, in its order, at most ``limit``: each row as stored,
    column by column."""
    rows = connection.execute(
        # SQL text: names from ReplicatedTable, which checks them
        f"SELECT * FROM {table.name} WHERE {table.counter} > ? ORDER BY {table.counter} LIMIT ?",  # noqa: S608
        (after, limit),
    ).fetchall()
    return [dict(zip(row.keys(), tuple(row), strict=True)) for row in rows]


def clear_rows(connection: sqlite3.Connection, table: ReplicatedTable) -> None:
    """Delete every row of ``table``: a copy that starts again."""
    # SQL text: name from ReplicatedTable, which checks it
    connection.execute(f"DELETE FROM {table.name}")  # noqa: S608


def write_rows(connection: sqlite3.Connection, table: ReplicatedTable, rows: Sequence[dict[str, Any]]) -> None:
    """Write ``rows`` into ``table`` by its key, over the row there. The column names come from the rows, and must be
    columns of the table. A row is updated in place, never deleted and made again, so the rows that point to it stay
    valid."""
    if not rows:
        return
    columns = list(rows[0])
    known = {row[1] for row in connection.execute(f"PRAGMA table_info({table.name})")}
    if unknown := [column for column in columns if column not in known]:
        raise sqlite3.OperationalError(f"{table.name} has no column {unknown[0]}")
    names = ", ".join(columns)
    values = ", ".join(f":{column}" for column in columns)
    update = ", ".join(f"{column} = excluded.{column}" for column in columns if column not in table.key)
    then = f"UPDATE SET {update}" if update else "NOTHING"
    keys = ", ".join(table.key)
    connection.executemany(
        # SQL text: table names checked by ReplicatedTable; columns checked above
        f"INSERT INTO {table.name} ({names}) VALUES ({values}) ON CONFLICT ({keys}) DO {then}",  # noqa: S608
        rows,
    )


def now() -> int:
    """Now, as the records files keep times: UTC microseconds since 1970."""
    return time.time_ns() // 1_000


__all__ = [
    "REPLICATION_SQL",
    "ReplicatedTable",
    "clear_rows",
    "database_id",
    "identify",
    "move_replica_cursor",
    "next_change",
    "now",
    "read_page",
    "replica_cursors",
    "source_cursors",
    "write_rows",
]
