"""The metadata types of a lab's records. A type is a JSON Schema of :mod:`vxl_core.metadata`.

The metadata registry of a lab's records keeps each schema text once, by its hash (``metadata_schemas``); each type,
by its kind and name (``types``); and the versions of each type (``type_versions``). Like a schema registry, a version
never changes: a new schema text for a type is its next version."""

import json
import re
import sqlite3
from typing import Any

from pydantic import Field
from vxl_core.errors import NotFoundError, RejectedError
from vxl_core.files import Database
from vxl_core.metadata import IMAGING_TYPE_ID, VOXEL, AppliesTo, MetadataSchema, imaging_schema, schema_hash
from vxlib.schema import FrozenModel

from vxl.replication import next_change, now


class MetadataSchemaRef(FrozenModel):
    """1 version of a metadata type in the lab's records, such as ``("exaspim-imaging", 2)``."""

    type_id: str = Field(min_length=1)
    version: int = Field(ge=1)


class MetadataType(FrozenModel):
    """1 type of the registry, such as "exaSPIM imaging", with its newest version."""

    id: str
    applies_to: AppliesTo
    name: str
    version: int


_TYPES_OF_KIND = """
SELECT t.id, t.applies_to, t.name, max(v.version) AS version
FROM types AS t JOIN type_versions AS v ON v.type_id = t.id
WHERE t.archived_at IS NULL AND t.applies_to = ?
GROUP BY t.id ORDER BY t.name COLLATE NOCASE
"""


_TYPES_OFFERED = """
SELECT t.id, t.applies_to, t.name, max(v.version) AS version
FROM types AS t JOIN type_versions AS v ON v.type_id = t.id
WHERE t.archived_at IS NULL
AND t.id IN (SELECT type_id FROM station_procedure_types WHERE station_id = ? AND archived_at IS NULL)
GROUP BY t.id ORDER BY t.name COLLATE NOCASE
"""


class MetadataRegistry:
    """The registry of the lab's records in ``database``: reads only. :class:`~vxl.lab.LabRecords` imports a schema
    and links a procedure type to a station."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def schema(self, ref: MetadataSchemaRef) -> MetadataSchema | None:
        """The schema of 1 version of a type, or ``None`` when the records have no such version."""
        with self._database.transaction() as connection:
            return schema_of(connection, ref)

    def types(self, applies_to: AppliesTo) -> list[MetadataType]:
        """The types of 1 kind, by name, each with its newest version."""
        with self._database.transaction() as connection:
            rows = connection.execute(_TYPES_OF_KIND, (applies_to,)).fetchall()
        return [MetadataType.model_validate(dict(row)) for row in rows]

    def offered(self, station_id: str) -> list[MetadataType]:
        """The procedure types that the station ``station_id`` offers, by name, each with its newest version."""
        with self._database.transaction() as connection:
            rows = connection.execute(_TYPES_OFFERED, (station_id,)).fetchall()
        return [MetadataType.model_validate(dict(row)) for row in rows]


def schema_at(connection: sqlite3.Connection, ref: MetadataSchemaRef) -> MetadataSchema:
    """The schema of 1 version of a type. Raises :class:`NotFoundError` when the records have no such version."""
    if (schema := schema_of(connection, ref)) is None:
        raise NotFoundError(f"No version {ref.version} of the type {ref.type_id}.")
    return schema


def schema_of(connection: sqlite3.Connection, ref: MetadataSchemaRef) -> MetadataSchema | None:
    """The schema of 1 version of a type, or ``None`` when the records have no such version."""
    row = connection.execute(
        "SELECT s.body FROM type_versions AS v JOIN metadata_schemas AS s ON s.hash = v.schema_hash "
        "WHERE v.type_id = ? AND v.version = ?",
        (ref.type_id, ref.version),
    ).fetchone()
    return None if row is None else MetadataSchema(json.loads(row[0]))


def latest(
    connection: sqlite3.Connection, type_id: str, applies_to: AppliesTo
) -> tuple[MetadataSchemaRef, MetadataSchema]:
    """The newest version of the type ``type_id`` and its schema. Raises :class:`NotFoundError` for an unknown or
    archived type, and :class:`RejectedError` for a type of another kind."""
    row = connection.execute(
        "SELECT t.applies_to, max(v.version) FROM types AS t JOIN type_versions AS v ON v.type_id = t.id "
        "WHERE t.id = ? AND t.archived_at IS NULL GROUP BY t.id",
        (type_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"No type {type_id}.")
    if row[0] != applies_to:
        raise RejectedError(f"The type {type_id} is a {row[0]} type, not a {applies_to} type.")
    ref = MetadataSchemaRef(type_id=type_id, version=int(row[1]))
    return ref, schema_at(connection, ref)


def import_schema(connection: sqlite3.Connection, schema: MetadataSchema, by: str) -> tuple[MetadataType, bool]:
    """Find the type of ``schema`` by its kind and title, or make it, and add the schema as its next version when the
    text is new. Give back the type with its newest version, and whether a version was added."""
    row = connection.execute(
        "SELECT id FROM types WHERE applies_to = ? AND name = ? AND archived_at IS NULL",
        (schema.applies_to, schema.title),
    ).fetchone()
    type_id = row[0] if row is not None else _new_type_id(connection, schema.title)
    if row is None:
        connection.execute(
            "INSERT INTO types (id, applies_to, name, created_at, created_by, change_seq) VALUES (?, ?, ?, ?, ?, ?)",
            (type_id, schema.applies_to, schema.title, now(), by, next_change(connection)),
        )
    last = connection.execute(
        "SELECT version, schema_hash FROM type_versions WHERE type_id = ? ORDER BY version DESC LIMIT 1", (type_id,)
    ).fetchone()
    added = last is None or last[1] != schema.hash
    if added:
        connection.execute(
            "INSERT INTO metadata_schemas (hash, body, created_at, created_by, change_seq) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (hash) DO NOTHING",
            (schema.hash, json.dumps(schema.body), now(), by, next_change(connection)),
        )
        connection.execute(
            "INSERT INTO type_versions (type_id, version, schema_hash, created_at, created_by, change_seq) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (type_id, 1 if last is None else last[0] + 1, schema.hash, now(), by, next_change(connection)),
        )
    version = 1 if last is None else last[0] + (1 if added else 0)
    return MetadataType(id=type_id, applies_to=schema.applies_to, name=schema.title, version=version), added


def lab_schemas(connection: sqlite3.Connection) -> list[MetadataSchema]:
    """The newest schema of each type that is not archived, when the lab made it: the built-in versions, which every
    lab has, are left out. By kind, then by name."""
    rows = connection.execute(
        "SELECT s.body FROM types AS t JOIN type_versions AS v ON v.type_id = t.id "
        "JOIN metadata_schemas AS s ON s.hash = v.schema_hash WHERE t.archived_at IS NULL AND v.created_by != ? "
        "AND v.version = (SELECT max(version) FROM type_versions WHERE type_id = t.id) "
        "ORDER BY t.applies_to, t.name COLLATE NOCASE",
        (VOXEL,),
    )
    return [MetadataSchema(json.loads(row[0])) for row in rows.fetchall()]


def procedure_type_names(connection: sqlite3.Connection) -> dict[str, str]:
    """The name of each procedure type that is not archived, by id."""
    rows = connection.execute("SELECT id, name FROM types WHERE applies_to = 'procedure' AND archived_at IS NULL")
    return {row[0]: row[1] for row in rows.fetchall()}


def link_station(connection: sqlite3.Connection, station_id: str, type_id: str, by: str) -> None:
    """Make the station ``station_id`` offer the procedure type ``type_id``. Linking again changes nothing."""
    latest(connection, type_id, "procedure")
    connection.execute(
        "INSERT INTO station_procedure_types (station_id, type_id, created_at, created_by, change_seq) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (station_id, type_id) DO UPDATE SET archived_at = NULL, "
        "change_seq = excluded.change_seq WHERE station_procedure_types.archived_at IS NOT NULL",
        (station_id, type_id, now(), by, next_change(connection)),
    )


def unlink_station(connection: sqlite3.Connection, station_id: str, type_id: str) -> None:
    """Make the station ``station_id`` no longer offer the procedure type ``type_id``."""
    connection.execute(
        "UPDATE station_procedure_types SET archived_at = ?, change_seq = ? WHERE station_id = ? AND type_id = ? "
        "AND archived_at IS NULL",
        (now(), next_change(connection), station_id, type_id),
    )


def _new_type_id(connection: sqlite3.Connection, title: str) -> str:
    """An id for a new type, from its title: ``exaSPIM imaging`` gives ``exaspim-imaging``."""
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "type"
    found, number = base, 1
    while connection.execute("SELECT 1 FROM types WHERE id = ?", (found,)).fetchone() is not None:
        number += 1
        found = f"{base}-{number}"
    return found


PROJECT_TYPE_ID = "voxel-project"
EXPERIMENT_TYPE_ID = "voxel-experiment"
SPECIMEN_TYPE_ID = "voxel-specimen"
"""The ids of the built-in Project, Experiment and Specimen types (no fields)."""

PROJECT_METADATA_SCHEMA: dict[str, Any] = {
    "title": "Project",
    "type": "object",
    "additionalProperties": False,
    "x-voxel-applies-to": "project",
}
EXPERIMENT_METADATA_SCHEMA: dict[str, Any] = {
    "title": "Experiment",
    "type": "object",
    "additionalProperties": False,
    "x-voxel-applies-to": "experiment",
}
SPECIMEN_METADATA_SCHEMA: dict[str, Any] = {
    "title": "Specimen",
    "type": "object",
    "additionalProperties": False,
    "x-voxel-applies-to": "specimen",
}
"""The schemas of the built-in Project, Experiment and Specimen types: no fields, until the lab imports its own."""

METADATA_SQL = """
-- The metadata registry: each schema text once, by its hash; each type, and its versions.
CREATE TABLE metadata_schemas (
    hash TEXT PRIMARY KEY CHECK (length(hash) = 64),
    body TEXT NOT NULL CHECK (json_valid(body) AND json_type(body) = 'object'),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    change_seq INTEGER NOT NULL UNIQUE
) STRICT;
CREATE TABLE types (
    id TEXT PRIMARY KEY,
    applies_to TEXT NOT NULL CHECK (applies_to IN ('project', 'experiment', 'specimen', 'procedure')),
    name TEXT NOT NULL CHECK (length(name) > 0),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE,
    UNIQUE (id, applies_to)
) STRICT;
CREATE UNIQUE INDEX types_name ON types(applies_to, name) WHERE archived_at IS NULL;
CREATE TABLE type_versions (
    type_id TEXT NOT NULL REFERENCES types(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    schema_hash TEXT NOT NULL REFERENCES metadata_schemas(hash),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (type_id, version)
) STRICT;

-- The procedure types that each station offers. The lab links Imaging when it adds a station.
CREATE TABLE station_procedure_types (
    station_id TEXT NOT NULL,
    type_id TEXT NOT NULL,
    applies_to TEXT NOT NULL DEFAULT 'procedure' CHECK (applies_to = 'procedure'),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (station_id, type_id),
    FOREIGN KEY (type_id, applies_to) REFERENCES types(id, applies_to)
) STRICT;
"""
"""The tables of the metadata registry, and of the procedure types that each station offers."""


def _metadata_seed() -> list[tuple[str, tuple[str, ...], tuple[Any, ...]]]:
    imaging = imaging_schema().body
    made = ("created_at", "created_by")
    built_in = (
        (PROJECT_TYPE_ID, "project", "Project", PROJECT_METADATA_SCHEMA),
        (EXPERIMENT_TYPE_ID, "experiment", "Experiment", EXPERIMENT_METADATA_SCHEMA),
        (SPECIMEN_TYPE_ID, "specimen", "Specimen", SPECIMEN_METADATA_SCHEMA),
        (IMAGING_TYPE_ID, "procedure", "Imaging", imaging),
    )
    return [
        *(
            ("metadata_schemas", ("hash", "body", *made), (schema_hash(body), json.dumps(body), 0, VOXEL))
            for _, _, _, body in built_in
        ),
        *(
            ("types", ("id", "applies_to", "name", *made), (type_id, kind, name, 0, VOXEL))
            for type_id, kind, name, _ in built_in
        ),
        *(
            ("type_versions", ("type_id", "version", "schema_hash", *made), (type_id, 1, schema_hash(body), 0, VOXEL))
            for type_id, _, _, body in built_in
        ),
    ]


METADATA_SEED = _metadata_seed()
"""The built-in rows: the schemas, types and first versions of Project, Experiment, Specimen and Imaging. Each is a
table, its columns and their values."""


__all__ = [
    "EXPERIMENT_METADATA_SCHEMA",
    "EXPERIMENT_TYPE_ID",
    "METADATA_SEED",
    "METADATA_SQL",
    "PROJECT_METADATA_SCHEMA",
    "PROJECT_TYPE_ID",
    "SPECIMEN_METADATA_SCHEMA",
    "SPECIMEN_TYPE_ID",
    "MetadataRegistry",
    "MetadataSchemaRef",
    "MetadataType",
    "import_schema",
    "latest",
    "link_station",
    "schema_at",
    "schema_of",
    "unlink_station",
]
