"""The metadata types of a hub's records. A type is a JSON Schema of :mod:`vxlib.domain.metadata`.

The metadata registry of a hub's records keeps each schema text once, by its hash (``metadata_schemas``); each type,
by its kind and name (``types``); and the versions of each type (``type_versions``). Like a schema registry, a version
never changes: a new schema text for a type is its next version."""

import json
import re
from typing import Any

from vxlib.domain import VOXEL
from vxlib.domain.metadata import (
    IMAGING_TYPE_ID,
    AppliesTo,
    MetadataSchema,
    MetadataSchemaRef,
    imaging_schema,
    schema_hash,
)
from vxlib.issues import NotFoundError, RejectedError
from vxlib.schema import FrozenModel
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import now
from vxl_app.hub import SeedRow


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


class MetadataTypesReader:
    """The metadata types of the hub's records in ``database``: the reads."""

    def __init__(self, database: DatabaseReader) -> None:
        self._reader = database

    def types(self, applies_to: AppliesTo) -> list[MetadataType]:
        """The types of 1 kind, by name, each with its newest version."""
        return self._reader.query(MetadataType, _TYPES_OF_KIND, (applies_to,))

    def offered(self, station_id: str) -> list[MetadataType]:
        """The procedure types that the station ``station_id`` offers, by name, each with its newest version."""
        return self._reader.query(MetadataType, _TYPES_OFFERED, (station_id,))

    def schema(self, ref: MetadataSchemaRef) -> MetadataSchema | None:
        """The schema of 1 version of a type, or ``None`` when the records have no such version."""
        rows = self._reader.query(
            dict[str, str],
            "SELECT s.body FROM type_versions AS v JOIN metadata_schemas AS s ON s.hash = v.schema_hash "
            "WHERE v.type_id = ? AND v.version = ?",
            (ref.type_id, ref.version),
        )
        return MetadataSchema(json.loads(rows[0]["body"])) if rows else None

    def schema_at(self, ref: MetadataSchemaRef) -> MetadataSchema:
        """The schema of 1 version of a type. Raises :class:`NotFoundError` when the records have no such version."""
        if (schema := self.schema(ref)) is None:
            raise NotFoundError(f"No version {ref.version} of the type {ref.type_id}.")
        return schema

    def require_active(self, type_id: str, applies_to: AppliesTo) -> None:
        """Check a type before linking it to a record or Station."""
        rows = self._reader.query(
            dict[str, str], "SELECT applies_to FROM types WHERE id = ? AND archived_at IS NULL", (type_id,)
        )
        if not rows:
            raise NotFoundError(f"No type {type_id}.")
        kind = rows[0]["applies_to"]
        if kind != applies_to:
            raise RejectedError(f"The type {type_id} is a {kind} type, not a {applies_to} type.")

    def custom_schemas(self) -> list[MetadataSchema]:
        """The newest schema of each type that is not archived, when the hub made it: the built-in versions, which
        every hub has, are left out. By kind, then by name."""
        rows = self._reader.query(
            dict[str, str],
            "SELECT s.body FROM types AS t JOIN type_versions AS v ON v.type_id = t.id "
            "JOIN metadata_schemas AS s ON s.hash = v.schema_hash WHERE t.archived_at IS NULL AND v.created_by != ? "
            "AND v.version = (SELECT max(version) FROM type_versions WHERE type_id = t.id) "
            "ORDER BY t.applies_to, t.name COLLATE NOCASE",
            (VOXEL,),
        )
        return [MetadataSchema(json.loads(row["body"])) for row in rows]


class MetadataTypes(MetadataTypesReader):
    """The metadata types of the hub's records in ``database``: every read, and every change."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._db = database

    def import_schema(self, schema: MetadataSchema, by: str) -> tuple[MetadataType, bool]:
        """Find the type of ``schema`` by its kind and title, or make it, and add the schema as its next version when
        the text is new. Give back the type with its newest version, and whether a version was added."""
        database = self._db
        rows = database.query(
            dict[str, str],
            "SELECT id FROM types WHERE applies_to = ? AND name = ? AND archived_at IS NULL",
            (schema.applies_to, schema.title),
        )
        type_id = rows[0]["id"] if rows else self._new_type_id(schema.title)
        if not rows:
            database.execute(
                "INSERT INTO types (id, applies_to, name, created_at, created_by) VALUES (?, ?, ?, ?, ?)",
                (type_id, schema.applies_to, schema.title, now(), by),
            )
        versions = database.query(
            dict[str, Any],
            "SELECT version, schema_hash FROM type_versions WHERE type_id = ? ORDER BY version DESC LIMIT 1",
            (type_id,),
        )
        last = versions[0] if versions else None
        added = last is None or last["schema_hash"] != schema.hash
        if added:
            database.execute(
                "INSERT INTO metadata_schemas (hash, body, created_at, created_by) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (hash) DO NOTHING",
                (schema.hash, json.dumps(schema.body), now(), by),
            )
            database.execute(
                "INSERT INTO type_versions (type_id, version, schema_hash, created_at, created_by) "
                "VALUES (?, ?, ?, ?, ?)",
                (type_id, 1 if last is None else last["version"] + 1, schema.hash, now(), by),
            )
        version = 1 if last is None else last["version"] + (1 if added else 0)
        return MetadataType(id=type_id, applies_to=schema.applies_to, name=schema.title, version=version), added

    def link_station(self, station_id: str, type_id: str, by: str) -> None:
        """Make the station ``station_id`` offer the procedure type ``type_id``. Linking again changes nothing."""
        self.require_active(type_id, "procedure")
        self._db.execute(
            "INSERT INTO station_procedure_types (station_id, type_id, created_at, created_by) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (station_id, type_id) DO UPDATE SET archived_at = NULL "
            "WHERE station_procedure_types.archived_at IS NOT NULL",
            (station_id, type_id, now(), by),
        )

    def unlink_station(self, station_id: str, type_id: str) -> None:
        """Make the station ``station_id`` no longer offer the procedure type ``type_id``."""
        self._db.execute(
            "UPDATE station_procedure_types SET archived_at = ? WHERE station_id = ? AND type_id = ? "
            "AND archived_at IS NULL",
            (now(), station_id, type_id),
        )

    def _new_type_id(self, title: str) -> str:
        """An id for a new type, from its title: ``exaSPIM imaging`` gives ``exaspim-imaging``."""
        base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "type"
        found, number = base, 1
        while self._db.scalar(bool, "SELECT EXISTS (SELECT 1 FROM types WHERE id = ?)", (found,)):
            number += 1
            found = f"{base}-{number}"
        return found


SAMPLE_TYPE_ID = "voxel-sample"
"""The ids of the built-in Sample types (no fields)."""

SAMPLE_METADATA_SCHEMA: dict[str, Any] = {
    "title": "Sample",
    "type": "object",
    "additionalProperties": False,
    "x-voxel-applies-to": "sample",
}
"""The schemas of the built-in Sample types: no fields, until the hub imports its own."""

METADATA_SQL = """
-- The metadata registry: each schema text once, by its hash; each type, and its versions.
CREATE TABLE metadata_schemas (
    hash TEXT PRIMARY KEY CHECK (length(hash) = 64),
    body TEXT NOT NULL CHECK (json_valid(body) AND json_type(body) = 'object'),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
CREATE TABLE types (
    id TEXT PRIMARY KEY,
    applies_to TEXT NOT NULL CHECK (applies_to IN ('sample', 'procedure')),
    name TEXT NOT NULL CHECK (length(name) > 0),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    UNIQUE (id, applies_to)
) STRICT;
CREATE UNIQUE INDEX types_name ON types(applies_to, name) WHERE archived_at IS NULL;
CREATE TABLE type_versions (
    type_id TEXT NOT NULL REFERENCES types(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    schema_hash TEXT NOT NULL REFERENCES metadata_schemas(hash),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    PRIMARY KEY (type_id, version)
) STRICT;

-- The procedure types that each station offers. The hub links Imaging when it adds a station.
CREATE TABLE station_procedure_types (
    station_id TEXT NOT NULL,
    type_id TEXT NOT NULL,
    applies_to TEXT NOT NULL DEFAULT 'procedure' CHECK (applies_to = 'procedure'),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    PRIMARY KEY (station_id, type_id),
    FOREIGN KEY (type_id, applies_to) REFERENCES types(id, applies_to)
) STRICT;
"""
"""The tables of the metadata registry, and of the procedure types that each station offers."""


def _metadata_seed() -> list[SeedRow]:
    imaging = imaging_schema().body
    made = ("created_at", "created_by")
    built_in = (
        (SAMPLE_TYPE_ID, "sample", "Sample", SAMPLE_METADATA_SCHEMA),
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
"""The built-in rows: the schemas, types and first versions of Sample and Imaging. Each is a
table, its columns and their values."""


__all__ = [
    "METADATA_SEED",
    "METADATA_SQL",
    "SAMPLE_METADATA_SCHEMA",
    "SAMPLE_TYPE_ID",
    "MetadataType",
    "MetadataTypes",
    "MetadataTypesReader",
]
