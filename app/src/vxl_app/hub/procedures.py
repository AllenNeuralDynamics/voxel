"""Procedures: a procedure is 1 thing that a person did to samples, such as a perfusion or the imaging of 1 task of
an acquisition. Each sample is its input or its output (W3C PROV)."""

import logging
import uuid
from typing import Any, Literal

from pydantic import Field
from vxlib.domain.acquisition import Acquisition
from vxlib.domain.metadata import IMAGING_TYPE_ID, MetadataSchemaRef
from vxlib.issues import NotFoundError, RejectedError
from vxlib.schema import FrozenModel, RandomId, new_id
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import now
from vxl_app.hub.metadata_types import MetadataTypesReader
from vxl_app.hub.revisions import RevisionedRecord, RevisionedTable

logger = logging.getLogger(__name__)


type ProcedureStatus = Literal["running", "completed", "failed", "cancelled"]


class ProcedureAcquisition(FrozenModel):
    """The task of an acquisition that a procedure is."""

    acquisition_id: str
    task_id: str
    station_id: str


class NewProcedure(FrozenModel):
    """A procedure to record in the Hub. ``id`` is made by the caller, so that a request sent twice records it 1
    time."""

    id: RandomId = Field(default_factory=new_id)
    type: MetadataSchemaRef
    status: ProcedureStatus
    metadata: dict[str, Any] = Field(default_factory=dict)
    performed_by: str = Field(min_length=1)
    performed_by_name: str = Field(min_length=1)
    started_at: int
    ended_at: int | None
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)


class Procedure(RevisionedRecord):
    """1 procedure, its samples, and the task of an acquisition that it is, when it is one."""

    status: ProcedureStatus
    performed_by: str
    performed_by_name: str
    started_at: int
    ended_at: int | None
    inputs: list[str]
    outputs: list[str]
    acquisition: ProcedureAcquisition | None


class ProcedureChange(FrozenModel):
    metadata: dict[str, Any] = Field(default_factory=dict)


_PROCEDURES = RevisionedTable(
    "procedures",
    "procedure",
    columns=(
        ("status", "TEXT NOT NULL"),
        ("performed_by", "TEXT NOT NULL"),
        ("performed_by_name", "TEXT NOT NULL"),
        ("started_at", "INTEGER NOT NULL"),
        ("ended_at", "INTEGER"),
    ),
    constraints=(
        "CHECK (status IN ('running', 'completed', 'failed', 'cancelled'))",
        "CHECK (ended_at IS NULL OR ended_at >= started_at)",
    ),
)

_SELECT = """
SELECT p.id, p.revision, p.type_id, p.type_version, p.metadata, p.created_at, p.created_by,
       p.updated_at, p.updated_by, p.archived_at, p.status, p.performed_by, p.performed_by_name,
       p.started_at, p.ended_at,
       CASE WHEN a.id IS NOT NULL THEN json_object(
           'acquisition_id', a.id, 'task_id', pa.task_id, 'station_id', a.station_id
       ) END AS acquisition,
       (SELECT json_group_array(sample_id) FROM (
           SELECT sample_id FROM procedure_samples WHERE procedure_id = p.id AND role = 'input' ORDER BY sample_id
       )) AS inputs,
       (SELECT json_group_array(sample_id) FROM (
           SELECT sample_id FROM procedure_samples WHERE procedure_id = p.id AND role = 'output' ORDER BY sample_id
       )) AS outputs
FROM procedures p
LEFT JOIN procedure_acquisitions pa ON pa.procedure_id = p.id
LEFT JOIN acquisitions a ON a.id = pa.acquisition_id
"""


class ProceduresReader:
    def __init__(self, database: DatabaseReader) -> None:
        self._reader = database

    def get(self, procedure_id: str) -> Procedure | None:
        found = self._reader.query(Procedure, f"{_SELECT} WHERE p.id = ?", (procedure_id,))
        return found[0] if found else None

    def _existing(self, procedure_id: str) -> Procedure:
        if (procedure := self.get(procedure_id)) is None:
            raise NotFoundError(f"No procedure {procedure_id}.")
        return procedure

    def listed(self, sample_id: str | None = None) -> list[Procedure]:
        sql = f"{_SELECT} WHERE p.archived_at IS NULL"
        params: tuple[str, ...] = ()
        if sample_id is not None:
            sql += " AND p.id IN (SELECT procedure_id FROM procedure_samples WHERE sample_id = ?)"
            params = (sample_id,)
        return self._reader.query(Procedure, sql + " ORDER BY p.started_at, p.id", params)


class Procedures(ProceduresReader):
    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._db = database
        self._types = MetadataTypesReader(database)

    def _editable(self, procedure_id: str) -> Procedure:
        procedure = self._existing(procedure_id)
        if procedure.acquisition is not None:
            raise RejectedError("Only the acquisition can change this procedure.")
        return procedure

    def change(self, procedure_id: str, change: ProcedureChange, by: str) -> Procedure:
        _PROCEDURES.update(self._db, self._editable(procedure_id), by, metadata=change.metadata)
        return self._existing(procedure_id)

    def archive(self, procedure_id: str, by: str) -> Procedure:
        _PROCEDURES.update(self._db, self._editable(procedure_id), by, archived_at=now())
        return self._existing(procedure_id)

    def record(self, procedure: NewProcedure, by: str) -> Procedure:
        """Record a procedure with its samples, and the task of an acquisition that it is. Its metadata is checked
        by the type version that it names."""
        database = self._db
        samples = [*procedure.inputs, *procedure.outputs]
        if samples:
            missing = database.query(
                dict[str, str],
                "SELECT value AS id FROM json_each(?) WHERE value NOT IN (SELECT id FROM samples) LIMIT 1",
                (samples,),
            )
            if missing:
                raise NotFoundError(f"No sample {missing[0]['id']}.")
        if overlap := sorted(set(procedure.inputs) & set(procedure.outputs)):
            raise RejectedError(f"A sample is an input or an output, not both: {', '.join(overlap)}.")
        existing = self.get(procedure.id)
        if existing is not None and (
            existing.inputs != sorted(procedure.inputs) or existing.outputs != sorted(procedure.outputs)
        ):
            raise RejectedError(f"The id {procedure.id} is taken in procedures.")
        _PROCEDURES.insert(
            database,
            procedure.id,
            procedure.type,
            procedure.metadata,
            by,
            existing=existing,
            status=procedure.status,
            performed_by=procedure.performed_by,
            performed_by_name=procedure.performed_by_name,
            started_at=procedure.started_at,
            ended_at=procedure.ended_at,
        )
        database.execute_many(
            "INSERT INTO procedure_samples (procedure_id, sample_id, role) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            [
                (procedure.id, sample_id, role)
                for role, samples in (("input", procedure.inputs), ("output", procedure.outputs))
                for sample_id in samples
            ],
        )
        return self._existing(procedure.id)

    def index_imaging(self, station_id: str, run: Acquisition) -> None:
        aid = str(run.id)
        schema = run.metadata_schema
        known = self._types.schema(schema)
        if known and known.applies_to == "procedure" and schema.body == known.body:
            ref: MetadataSchemaRef = schema
        else:
            logger.warning(
                "Acquisition %s uses unknown or conflicting schema %s v%s. Keeping the frozen schema.",
                aid,
                schema.type_id,
                schema.version,
            )
            ref = MetadataSchemaRef(type_id=IMAGING_TYPE_ID, version=1)
        for task in run.tasks():
            if task.started_at is None:
                continue
            task_id = task.id
            sid = task.sample.id if task.sample else None
            status = "failed" if task.status == "interrupted" else task.status
            start = int(task.started_at.timestamp() * 1e6)
            end = int(task.ended_at.timestamp() * 1e6) if task.ended_at else None
            pid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"voxel:procedure:{aid}/{task_id}"))
            at = now()
            self._db.execute(
                """
                INSERT INTO procedures(id,revision,type_id,type_version,status,performed_by,performed_by_name,
                    started_at,ended_at,metadata,created_at,created_by,updated_at,updated_by)
                VALUES(?,1,?,?,?,?,?,?,?,'{}',?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status,ended_at=excluded.ended_at,
                    revision=procedures.revision+1,updated_at=excluded.updated_at
                WHERE procedures.status='running' AND (procedures.status,procedures.ended_at)
                    IS NOT (excluded.status,excluded.ended_at)
                """,
                (
                    pid,
                    ref.type_id,
                    ref.version,
                    status,
                    run.operator.id,
                    run.operator.name,
                    start,
                    end,
                    at,
                    station_id,
                    at,
                    station_id,
                ),
            )
            linked = bool(sid and self._db.scalar(bool, "SELECT EXISTS (SELECT 1 FROM samples WHERE id=?)", (sid,)))
            self._db.execute(
                "INSERT INTO procedure_acquisitions(acquisition_id,task_id,procedure_id,unresolved_sample_id) "
                "VALUES (?,?,?,?) ON CONFLICT(acquisition_id,task_id) DO NOTHING",
                (aid, task_id, pid, None if linked else sid),
            )
            if linked:
                self._db.execute(
                    "INSERT INTO procedure_samples(procedure_id,sample_id,role) "
                    "VALUES(?,?,'input') ON CONFLICT DO NOTHING",
                    (pid, sid),
                )

    def resolve_sample(self, sample_id: str) -> None:
        """Attach a late sample to its imaging procedures in the sample registration transaction."""
        self._db.execute(
            "INSERT OR IGNORE INTO procedure_samples (procedure_id, sample_id, role) "
            "SELECT procedure_id, ?, 'input' FROM procedure_acquisitions WHERE unresolved_sample_id = ?",
            (sample_id, sample_id),
        )
        self._db.execute(
            "UPDATE procedure_acquisitions SET unresolved_sample_id = NULL WHERE unresolved_sample_id = ?", (sample_id,)
        )


PROCEDURES_SQL = (
    _PROCEDURES.sql
    + """CREATE TABLE procedure_samples (
    procedure_id TEXT NOT NULL REFERENCES procedures(id),
    sample_id TEXT NOT NULL REFERENCES samples(id),
    role TEXT NOT NULL CHECK (role IN ('input', 'output')),
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    PRIMARY KEY (procedure_id, sample_id)
) STRICT;
CREATE INDEX procedure_samples_sample ON procedure_samples(sample_id);
-- The task of an acquisition that a procedure is: 1 procedure per task.
CREATE TABLE procedure_acquisitions (
    acquisition_id TEXT NOT NULL REFERENCES acquisitions(id),
    task_id TEXT NOT NULL,
    unresolved_sample_id TEXT,
    procedure_id TEXT NOT NULL UNIQUE REFERENCES procedures(id),
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    PRIMARY KEY (acquisition_id, task_id)
) STRICT;
"""
)
"""The table of procedures with its history, the samples of each, and the acquisition task that each is."""


__all__ = [
    "PROCEDURES_SQL",
    "NewProcedure",
    "Procedure",
    "ProcedureAcquisition",
    "ProcedureChange",
    "ProcedureStatus",
    "Procedures",
    "ProceduresReader",
]
