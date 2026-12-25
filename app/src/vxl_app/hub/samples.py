"""Samples: a sample (a mouse, a brain, a slab) may come from parent samples."""

import base64
import hashlib
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, model_validator
from vxlib.domain.metadata import MetadataSchemaRef, SampleChoice
from vxlib.issues import NotFoundError, RejectedError
from vxlib.schema import FrozenModel, RandomId, new_id
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import now
from vxl_app.hub.metadata_types import SAMPLE_TYPE_ID
from vxl_app.hub.procedures import Procedures, ProcedureStatus
from vxl_app.hub.revisions import RevisionedRecord, RevisionedTable


class Sample(RevisionedRecord):
    """1 sample, and the samples it came from."""

    name: str
    parents: list[str]


class NewSample(FrozenModel):
    """A sample to add. ``id`` is made by the caller, so that a station can name it before the hub has it."""

    id: RandomId = Field(default_factory=new_id)
    name: str = Field(min_length=1)
    type: MetadataSchemaRef = MetadataSchemaRef(type_id=SAMPLE_TYPE_ID, version=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    parents: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _queued_registration(cls, value: Any) -> Any:
        """Stations may still have registrations queued with a flat schema reference."""
        if isinstance(value, dict) and "type" not in value and ("type_id" in value or "type_version" in value):
            value = value.copy()
            value["type"] = {"type_id": value.pop("type_id", SAMPLE_TYPE_ID), "version": value.pop("type_version", 1)}
        return value


class SampleChange(FrozenModel):
    name: str | None = Field(default=None, min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


_SAMPLES = RevisionedTable(
    "samples",
    "sample",
    columns=(("name", "TEXT NOT NULL CHECK(length(trim(name)) > 0)"),),
    indexes=("CREATE INDEX samples_name ON samples(name COLLATE NOCASE) WHERE archived_at IS NULL;",),
)

_SELECT = """
SELECT id, name, revision, type_id, type_version, metadata, created_at, created_by, updated_at, updated_by, archived_at,
       (SELECT json_group_array(parent_id) FROM (
            SELECT parent_id FROM sample_parents WHERE sample_id = samples.id ORDER BY parent_id
       )) AS parents
FROM samples
"""


class _SampleName(SampleChoice):
    archived_at: int | None


class SampleRelative(_SampleName):
    """A direct physical parent or child, including an archived one."""

    type_id: str
    type_name: str


class SampleDetail(RevisionedRecord):
    name: str
    type_name: str
    parents: list[SampleRelative]
    children: list[SampleRelative]


class LastProcedure(FrozenModel):
    id: str
    type_id: str
    type_name: str
    started_at: int
    status: ProcedureStatus


class SampleSummary(SampleChoice):
    type_id: str
    type_name: str
    type_version: int
    created_at: int
    procedure_count: int
    run_count: int
    last_procedure: LastProcedure | None


class SamplePage(FrozenModel):
    items: list[SampleSummary]
    next_cursor: str | None
    total: int


type SampleSort = Literal["name", "type", "created", "last_procedure", "procedures", "runs"]


class SampleQuery(FrozenModel):
    """Match all filters, accepting any of the values within a repeated filter."""

    q: str = Field(default="", description="Substring of the sample name or the exact sample ID.")
    type_id: list[str] = Field(default_factory=list)
    parent: list[str] = Field(default_factory=list, description="Direct physical parent IDs.")
    has_runs: bool | None = None
    sort: SampleSort = "name"
    desc: bool = False
    limit: int = Field(default=100, ge=1, le=1000)
    cursor: str | None = None

    def where(self) -> tuple[str, list[object]]:
        terms: list[str] = []
        values: list[object] = []
        if term := self.q.strip():
            terms.append("(instr(lower(name), lower(?)) OR id = ?)")
            values.extend((term, term))
        if self.type_id:
            terms.append("type_id IN (SELECT value FROM json_each(?))")
            values.append(self.type_id)
        if self.parent:
            terms.append(
                "id IN (SELECT sample_id FROM sample_parents WHERE parent_id IN (SELECT value FROM json_each(?)))"
            )
            values.append(self.parent)
        if self.has_runs is not None:
            terms.append("run_count > 0" if self.has_runs else "run_count = 0")
        return " AND ".join(terms) or "1", values


_RELATIVES = """
SELECT s.id, s.name, s.archived_at, s.type_id, t.name AS type_name
FROM samples s JOIN types t ON t.id = s.type_id
"""

# Read only the sample's own procedures, whether the sample was an input or an output.
# Keep these aggregates separate from parent links so a second parent never multiplies counts.
_DIRECTORY = """
FROM (
    SELECT s.id, s.name, s.type_id, t.name AS type_name, s.type_version, s.created_at,
           (SELECT count(*) FROM procedure_samples ps JOIN procedures p ON p.id = ps.procedure_id
            WHERE ps.sample_id = s.id AND p.archived_at IS NULL) AS procedure_count,
           (SELECT count(DISTINCT pa.acquisition_id) FROM procedure_samples ps
            JOIN procedure_acquisitions pa ON pa.procedure_id = ps.procedure_id
            WHERE ps.sample_id = s.id) AS run_count,
           (SELECT json_object('id', p.id, 'type_id', p.type_id, 'type_name', pt.name,
                               'started_at', p.started_at, 'status', p.status)
            FROM procedure_samples ps JOIN procedures p ON p.id = ps.procedure_id
            JOIN types pt ON pt.id = p.type_id
            WHERE ps.sample_id = s.id AND p.archived_at IS NULL
            ORDER BY p.started_at DESC, p.id DESC LIMIT 1) AS last_procedure
    FROM samples s JOIN types t ON t.id = s.type_id
    WHERE s.archived_at IS NULL
) WHERE
"""
_SORTS: dict[SampleSort, str] = {
    "name": "name COLLATE NOCASE",
    "type": "type_name COLLATE NOCASE",
    "created": "created_at",
    "last_procedure": "last_procedure ->> '$.started_at'",
    "procedures": "procedure_count",
    "runs": "run_count",
}
_CURSOR = TypeAdapter(tuple[str, str | Annotated[int, Field(ge=-(2**63), lt=2**63)] | None, str])


class _Row(SampleSummary):
    sort_key: str | int | None


class SamplesReader:
    def __init__(self, database: DatabaseReader) -> None:
        self._reader = database

    def get(self, sample_id: str) -> Sample | None:
        found = self._reader.query(Sample, f"{_SELECT} WHERE id = ?", (sample_id,))
        return found[0] if found else None

    def _existing(self, sample_id: str) -> Sample:
        if (sample := self.get(sample_id)) is None:
            raise NotFoundError(f"No sample {sample_id}.")
        return sample

    def detail(self, sample_id: str) -> SampleDetail:
        """Read the record and both directions of its immediate lineage in one snapshot."""
        sample = self._existing(sample_id)
        parents = self._reader.query(
            SampleRelative,
            _RELATIVES
            + "JOIN sample_parents l ON s.id = l.parent_id WHERE l.sample_id = ? ORDER BY s.name COLLATE NOCASE, s.id",
            (sample_id,),
        )
        children = self._reader.query(
            SampleRelative,
            _RELATIVES
            + "JOIN sample_parents l ON s.id = l.sample_id WHERE l.parent_id = ? ORDER BY s.name COLLATE NOCASE, s.id",
            (sample_id,),
        )
        return SampleDetail(
            **sample.model_dump(exclude={"parents"}),
            type_name=self._reader.scalar(str, "SELECT name FROM types WHERE id = ?", (sample.type_id,)),
            parents=parents,
            children=children,
        )

    def search(self, query: SampleQuery) -> SamplePage:
        """Page active samples, keeping ties deterministic and missing procedure dates last."""
        signature = hashlib.sha256(query.model_dump_json(exclude={"cursor", "limit"}).encode()).hexdigest()
        where, values = query.where()
        order, op = ("DESC", "<") if query.desc else ("ASC", ">")
        key = _SORTS[query.sort]
        sql = "SELECT *, " + key + " AS sort_key " + _DIRECTORY + where
        after: tuple[object, ...] = ()
        if query.cursor is not None:
            try:
                previous, value, sample_id = _CURSOR.validate_json(base64.urlsafe_b64decode(query.cursor), strict=True)
            except ValueError:
                raise RejectedError("Invalid sample cursor.") from None
            if signature != previous:
                raise RejectedError("The sample query changed. Start with the first page.")
            if value is None:
                sql += " AND sort_key IS NULL AND id " + op + " ?"
                after = (sample_id,)
            else:
                sql += " AND ((sort_key, id) " + op + " (?, ?) OR sort_key IS NULL)"
                after = (value, sample_id)
        sql += " ORDER BY sort_key " + order + " NULLS LAST, id " + order + " LIMIT ?"
        total = self._reader.scalar(int, "SELECT count(*) " + _DIRECTORY + where, values)
        rows = self._reader.query(_Row, sql, (*values, *after, query.limit + 1))
        cursor = None
        if len(rows) > query.limit:
            rows.pop()
            last = rows[-1]
            cursor = base64.urlsafe_b64encode(_CURSOR.dump_json((signature, last.sort_key, last.id))).decode()
        return SamplePage(items=[*rows], total=total, next_cursor=cursor)

    def listed(self, q: str = "", limit: int | None = None) -> list[Sample]:
        return self._reader.query(
            Sample,
            f"""{_SELECT} WHERE archived_at IS NULL AND (instr(lower(name), lower(?)) OR id = ?)
            ORDER BY name COLLATE NOCASE, id LIMIT ?""",
            (q.strip(), q.strip(), limit if limit is not None else -1),
        )

    def names(self, ids: list[str]) -> dict[str, str]:
        """Labels for a page of references, without loading sample metadata or lineage."""
        rows = self._reader.query(
            dict[str, str],
            "SELECT id,name FROM samples WHERE id IN (SELECT value FROM json_each(?))",
            (ids,),
        )
        return {row["id"]: row["name"] for row in rows}

    def directory(self) -> dict[str, str | None]:
        """Include archived IDs, without offering their names or loading metadata and lineage."""
        rows = self._reader.query(_SampleName, "SELECT id, name, archived_at FROM samples")
        return {row.id: row.name if row.archived_at is None else None for row in rows}


class Samples(SamplesReader):
    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._db = database
        self._procedures = Procedures(database)

    def change(self, sample_id: str, change: SampleChange, by: str) -> Sample:
        sample = self._existing(sample_id)
        name = sample.name if change.name is None else change.name.strip()
        _SAMPLES.update(self._db, sample, by, name=name, metadata=change.metadata)
        return self._existing(sample_id)

    def archive(self, sample_id: str, by: str) -> Sample:
        _SAMPLES.update(self._db, self._existing(sample_id), by, archived_at=now())
        return self._existing(sample_id)

    def add(self, sample: NewSample, by: str) -> Sample:
        """Register the sample, its lineage and any waiting imaging links together."""
        _SAMPLES.insert(
            self._db,
            sample.id,
            sample.type,
            sample.metadata,
            by,
            existing=self.get(sample.id),
            name=sample.name.strip(),
        )
        for parent in sample.parents:
            self._link(sample.id, parent, by)
        self._procedures.resolve_sample(sample.id)
        return self._existing(sample.id)

    def link(self, sample_id: str, parent_id: str, by: str) -> Sample:
        self._link(sample_id, parent_id, by)
        return self._existing(sample_id)

    def _link(self, sample_id: str, parent_id: str, by: str) -> None:
        for key in (sample_id, parent_id):
            if not self._db.scalar(
                bool, "SELECT EXISTS (SELECT 1 FROM samples WHERE id = ? AND archived_at IS NULL)", (key,)
            ):
                raise NotFoundError(f"No sample {key}.")
        if self._db.scalar(
            bool,
            """
            WITH RECURSIVE ancestors(id) AS (
                VALUES (?) UNION SELECT parent_id FROM sample_parents JOIN ancestors ON sample_id = ancestors.id
            ) SELECT EXISTS (SELECT 1 FROM ancestors WHERE id = ?)
        """,
            (parent_id, sample_id),
        ):
            raise RejectedError("This parent would create a cycle in sample lineage.")
        self._db.execute(
            "INSERT INTO sample_parents(sample_id,parent_id,created_at,created_by) "
            "VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
            (sample_id, parent_id, now(), by),
        )


SAMPLES_SQL = (
    _SAMPLES.sql
    + """CREATE TABLE sample_parents (
    sample_id TEXT NOT NULL REFERENCES samples(id),
    parent_id TEXT NOT NULL REFERENCES samples(id),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    PRIMARY KEY (sample_id, parent_id),
    CHECK (sample_id <> parent_id)
) STRICT;
CREATE INDEX sample_parents_parent ON sample_parents(parent_id, sample_id);
"""
)
"""The table of samples with its history, and the samples that each came from."""


__all__ = [
    "SAMPLES_SQL",
    "NewSample",
    "Sample",
    "SampleChange",
    "SampleDetail",
    "SamplePage",
    "SampleQuery",
    "SampleSummary",
    "Samples",
    "SamplesReader",
]
