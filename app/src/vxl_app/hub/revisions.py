"""Metadata validation and revision history for Hub samples and procedures."""

from dataclasses import dataclass
from typing import Any

from vxlib.domain.metadata import AppliesTo, MetadataSchema, MetadataSchemaRef
from vxlib.issues import RejectedError
from vxlib.schema import FrozenModel
from vxlib.sqlite import Database

from vxl_app.db.base import now
from vxl_app.hub.metadata_types import MetadataTypesReader


class RevisionedRecord(FrozenModel):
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


_COLUMNS = (
    ("revision", "INTEGER NOT NULL CHECK (revision >= 1)"),
    ("type_id", "TEXT NOT NULL"),
    ("applies_to", "TEXT NOT NULL DEFAULT '{kind}' CHECK (applies_to = '{kind}')"),
    ("type_version", "INTEGER NOT NULL"),
    ("metadata", "TEXT NOT NULL CHECK (json_valid(metadata) AND json_type(metadata) = 'object')"),
    ("created_at", "INTEGER NOT NULL"),
    ("created_by", "TEXT NOT NULL"),
    ("updated_at", "INTEGER NOT NULL"),
    ("updated_by", "TEXT NOT NULL"),
    ("archived_at", "INTEGER"),
)
_TYPE_KEYS = (
    "FOREIGN KEY (type_id, applies_to) REFERENCES types(id, applies_to)",
    "FOREIGN KEY (type_id, type_version) REFERENCES type_versions(type_id, version)",
)


@dataclass(frozen=True, slots=True)
class RevisionedTable:
    """A table and its history. Writes run in the calling entity's transaction."""

    name: str
    kind: AppliesTo
    columns: tuple[tuple[str, str], ...]
    constraints: tuple[str, ...] = ()
    indexes: tuple[str, ...] = ()

    @property
    def sql(self) -> str:
        fields = [f"{name} {definition.format(kind=self.kind)}" for name, definition in self.columns + _COLUMNS]
        counter = "change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE"
        table = ["id TEXT PRIMARY KEY", *fields, counter, *self.constraints, *_TYPE_KEYS]
        history = ["id TEXT NOT NULL", *fields, counter, "PRIMARY KEY (id, revision)"]
        return (
            self._create(self.name, table)
            + "".join(f"{index}\n" for index in self.indexes)
            + self._create(f"{self.name}_history", history)
        )

    @staticmethod
    def _create(name: str, lines: list[str]) -> str:
        return f"CREATE TABLE {name} (\n    " + ",\n    ".join(lines) + "\n) STRICT;\n"

    @staticmethod
    def _check(schema: MetadataSchema, metadata: dict[str, Any]) -> None:
        if problems := schema.problems(metadata):
            detail = "; ".join(f"{'.'.join(map(str, path)) or 'metadata'}: {message}" for path, message in problems)
            raise RejectedError(f"The metadata does not fit {schema.title}: {detail}.")

    def insert(
        self,
        db: Database,
        row_id: str,
        ref: MetadataSchemaRef,
        metadata: dict[str, Any],
        by: str,
        *,
        existing: RevisionedRecord | None,
        **fields: Any,
    ) -> None:
        """Check the exact schema version and accept retries only for matching records."""
        if fields.keys() != dict(self.columns).keys():
            raise ValueError(f"Unexpected columns for {self.name}.")
        types = MetadataTypesReader(db)
        types.require_active(ref.type_id, self.kind)
        self._check(types.schema_at(ref), metadata)
        values = {"id": row_id, **fields, "type_id": ref.type_id, "type_version": ref.version, "metadata": metadata}
        if existing is not None:
            if existing.model_dump(include=set(values)) != values:
                raise RejectedError(f"The id {row_id} is taken in {self.name}.")
            return

        at = now()
        values.update(revision=1, created_at=at, created_by=by, updated_at=at, updated_by=by)
        names, marks = ", ".join(values), ", ".join(f":{name}" for name in values)
        db.execute(f"INSERT INTO {self.name} ({names}) VALUES ({marks})", values)  # noqa: S608

    def update(
        self,
        db: Database,
        current: RevisionedRecord,
        by: str,
        *,
        metadata: dict[str, Any] | None = None,
        **fields: Any,
    ) -> None:
        """Preserve the previous revision before applying a metadata patch or archiving."""
        if not fields.keys() <= {*dict(self.columns), "archived_at"}:
            raise ValueError(f"Unexpected columns for {self.name}.")
        if metadata is not None:
            ref = MetadataSchemaRef(type_id=current.type_id, version=current.type_version)
            schema = MetadataTypesReader(db).schema_at(ref)
            merged = schema.merged(current.metadata, metadata)
            self._check(schema, merged)
            fields["metadata"] = merged

        # Each history row takes its own change_seq for replication.
        kept = ", ".join(["id", *(name for name, _ in self.columns + _COLUMNS)])
        name = self.name
        db.execute(
            f"INSERT INTO {name}_history ({kept}) SELECT {kept} FROM {name} WHERE id = ?",  # noqa: S608
            (current.id,),
        )
        fields.update(revision=current.revision + 1, updated_at=now(), updated_by=by)
        assigned = ", ".join(f"{column} = :{column}" for column in fields)
        db.execute(f"UPDATE {name} SET {assigned} WHERE id = :id", {**fields, "id": current.id})  # noqa: S608
