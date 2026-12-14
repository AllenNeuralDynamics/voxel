"""What projects, experiments, specimens and procedures share: each is a typed row, with a revision, its type and
type version, and its metadata, checked by that version. A change keeps the old revision in the table's history."""

import json
import sqlite3
from typing import Any

from pydantic import Field
from vxl_core.errors import NotFoundError, RejectedError
from vxl_core.metadata import AppliesTo, MetadataSchema
from vxlib.schema import FrozenModel

from vxl.lab.metadata import MetadataSchemaRef, latest, schema_at
from vxl.replication import next_change, now


class TypedRow(FrozenModel):
    """The fields that every typed row has."""

    id: str
    revision: int
    type_id: str
    type_version: int
    metadata: dict[str, Any]
    created_at: int
    created_by: str
    updated_at: int
    updated_by: str
    archived_at: int | None


class TypedRowChange(FrozenModel):
    """A change to a typed row: a new name, metadata changes (a field set to ``None`` is left out), or both. The
    metadata is checked by the row's own type version."""

    name: str | None = Field(default=None, min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


def existing_row(connection: sqlite3.Connection, table: str, row_id: str) -> dict[str, Any]:
    """The row ``row_id`` of ``table``. Raises :class:`NotFoundError` when there is none."""
    if (found := row_of(connection, table, row_id)) is None:
        raise NotFoundError(f"No {table.removesuffix('s')} {row_id}.")
    return found


def row_of(connection: sqlite3.Connection, table: str, row_id: str) -> dict[str, Any] | None:
    """The row ``row_id`` of ``table``, with its metadata read and without the columns that only the file needs (its
    kind and its change number); ``None`` when there is none."""
    # SQL text: table names come from this package only
    row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()  # noqa: S608
    if row is None:
        return None
    found = {name: value for name, value in dict(row).items() if name not in ("applies_to", "change_seq")}
    found["metadata"] = json.loads(found["metadata"])
    return found


def insert(
    connection: sqlite3.Connection,
    table: str,
    applies_to: AppliesTo,
    row_id: str,
    own: dict[str, Any],
    type_ref: MetadataSchemaRef | str,
    metadata: dict[str, Any],
    by: str,
) -> dict[str, Any]:
    """Add the typed row ``row_id`` with its ``own`` columns, of the type ``type_ref`` (a type id for its newest
    version, or 1 version), with ``metadata`` checked by that version. A row with that id and the same content
    stays as it is, so a request sent twice adds it 1 time; with other content, it is refused."""
    ref, schema = _version(connection, type_ref, applies_to)
    _check(schema, metadata)
    existing = row_of(connection, table, row_id)
    if existing is not None:
        same = all(existing[name] == value for name, value in own.items())
        same = same and existing["type_id"] == ref.type_id and existing["metadata"] == metadata
        if not same:
            raise RejectedError(f"The id {row_id} is taken in {table}.")
        return existing
    at = now()
    columns = ("id", "revision", *own, "type_id", "type_version", "metadata", "created_at", "created_by")
    values = (row_id, 1, *own.values(), ref.type_id, ref.version, json.dumps(metadata), at, by)
    columns += ("updated_at", "updated_by", "change_seq")
    values += (at, by, next_change(connection))
    # SQL text: table and column names come from this package only
    connection.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",  # noqa: S608
        values,
    )
    return existing_row(connection, table, row_id)


def update(
    connection: sqlite3.Connection, table: str, row_id: str, own: dict[str, Any], metadata: dict[str, Any], by: str
) -> dict[str, Any]:
    """Change the row ``row_id``: its ``own`` columns, and its metadata to ``metadata`` (checked by its own type
    version). The old revision goes to the table's history first."""
    existing = existing_row(connection, table, row_id)
    ref = MetadataSchemaRef(type_id=existing["type_id"], version=existing["type_version"])
    schema = schema_at(connection, ref)
    _check(schema, metadata)
    _keep_history(connection, table, row_id)
    sets = {**own, "metadata": json.dumps(metadata), "revision": existing["revision"] + 1}
    sets |= {"updated_at": now(), "updated_by": by, "change_seq": next_change(connection)}
    # SQL text: table and column names come from this package only
    connection.execute(
        f"UPDATE {table} SET {', '.join(f'{name} = ?' for name in sets)} WHERE id = ?",  # noqa: S608
        (*sets.values(), row_id),
    )
    return existing_row(connection, table, row_id)


def changed(connection: sqlite3.Connection, table: str, row_id: str, change: TypedRowChange, by: str) -> dict[str, Any]:
    """Apply ``change`` to the row ``row_id``: its name, and its metadata changed field by field. A row without a
    name (a procedure) refuses a name."""
    existing = existing_row(connection, table, row_id)
    if change.name is not None and "name" not in existing:
        raise RejectedError(f"A {table.removesuffix('s')} has no name.", loc=("name",))
    ref = MetadataSchemaRef(type_id=existing["type_id"], version=existing["type_version"])
    schema = schema_at(connection, ref)
    own = {} if change.name is None else {"name": change.name.strip()}
    return update(connection, table, row_id, own, schema.merged(existing["metadata"], change.metadata), by)


def archive(connection: sqlite3.Connection, table: str, row_id: str, by: str) -> dict[str, Any]:
    """Archive the row ``row_id``: it stays, and lists leave it out."""
    existing = existing_row(connection, table, row_id)
    return update(connection, table, row_id, {"archived_at": now()}, existing["metadata"], by)


def _version(
    connection: sqlite3.Connection, type_ref: MetadataSchemaRef | str, applies_to: AppliesTo
) -> tuple[MetadataSchemaRef, MetadataSchema]:
    if isinstance(type_ref, str):
        return latest(connection, type_ref, applies_to)
    latest(connection, type_ref.type_id, applies_to)  # the type is known, and of this kind
    return type_ref, schema_at(connection, type_ref)


def _check(schema: MetadataSchema, metadata: dict[str, Any]) -> None:
    if problems := schema.problems(metadata):
        detail = "; ".join(f"{'.'.join(map(str, path)) or 'metadata'}: {message}" for path, message in problems)
        raise RejectedError(f"The metadata does not fit {schema.title}: {detail}.")


def _keep_history(connection: sqlite3.Connection, table: str, row_id: str) -> None:
    columns = [row[1] for row in connection.execute(f"PRAGMA table_info({table}_history)") if row[1] != "change_seq"]
    names = ", ".join(columns)
    # SQL text: table and column names come from this package only
    connection.execute(
        f"INSERT INTO {table}_history ({names}, change_seq) SELECT {names}, ? FROM {table} WHERE id = ?",  # noqa: S608
        (next_change(connection), row_id),
    )


_TYPED = """
    revision INTEGER NOT NULL CHECK (revision >= 1),
    type_id TEXT NOT NULL,
    applies_to TEXT NOT NULL DEFAULT '{kind}' CHECK (applies_to = '{kind}'),
    type_version INTEGER NOT NULL,
    metadata TEXT NOT NULL CHECK (json_valid(metadata) AND json_type(metadata) = 'object'),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    updated_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE"""
"""The columns of every typed row: its revision, its type and type version, its metadata, and who made and changed
it. SQL checks that the type is of the table's kind."""


TYPE_KEYS = """
    FOREIGN KEY (type_id, applies_to) REFERENCES types(id, applies_to),
    FOREIGN KEY (type_id, type_version) REFERENCES type_versions(type_id, version)"""


def typed_columns(kind: str) -> str:
    """The columns of every typed row of the kind ``kind``."""
    return _TYPED.format(kind=kind)


def history_table(table: str, columns: str) -> str:
    """A table of the old revisions of ``table``: the same columns, no links, and a new ``change_seq``."""
    return f"""
CREATE TABLE {table}_history (
    id TEXT NOT NULL,{columns},
    PRIMARY KEY (id, revision)
) STRICT;
"""


__all__ = [
    "TYPE_KEYS",
    "TypedRow",
    "TypedRowChange",
    "archive",
    "changed",
    "existing_row",
    "history_table",
    "insert",
    "row_of",
    "typed_columns",
    "update",
]
