"""Procedures, and the workflows that order them. A procedure is 1 thing that a person did to specimens, such as a
perfusion or the imaging of 1 task of an acquisition; each specimen is its input or its output (W3C PROV). A workflow
is the ordered procedure types that a specimen goes through; the next type that it has not done is its next step."""

import sqlite3
from typing import Any, Literal

from pydantic import Field
from vxl_core.errors import NotFoundError, RejectedError
from vxl_core.files import Database
from vxlib.schema import FrozenModel, RandomId, new_id

from vxl.lab import _typed
from vxl.lab._typed import TYPE_KEYS, TypedRow, history_table, typed_columns
from vxl.lab.metadata import MetadataSchemaRef, latest
from vxl.replication import next_change, now

_PROCEDURE_COLUMNS = """
    status TEXT NOT NULL,
    performed_by TEXT NOT NULL,
    performed_by_name TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER,""" + typed_columns("procedure")

PROCEDURES_SQL = f"""
-- Workflows: the ordered procedure types that a specimen goes through, by version.
CREATE TABLE workflows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(name) > 0),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE
) STRICT;
CREATE UNIQUE INDEX workflows_name ON workflows(name) WHERE archived_at IS NULL;
CREATE TABLE workflow_versions (
    workflow_id TEXT NOT NULL REFERENCES workflows(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (workflow_id, version)
) STRICT;
CREATE TABLE workflow_steps (
    workflow_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    position INTEGER NOT NULL CHECK (position >= 1),
    type_id TEXT NOT NULL,
    applies_to TEXT NOT NULL DEFAULT 'procedure' CHECK (applies_to = 'procedure'),
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (workflow_id, version, position),
    FOREIGN KEY (workflow_id, version) REFERENCES workflow_versions(workflow_id, version),
    FOREIGN KEY (type_id, applies_to) REFERENCES types(id, applies_to)
) STRICT;
CREATE TABLE specimen_workflows (
    specimen_id TEXT NOT NULL REFERENCES specimens(id),
    workflow_id TEXT NOT NULL,
    workflow_version INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (specimen_id, workflow_id),
    FOREIGN KEY (workflow_id, workflow_version) REFERENCES workflow_versions(workflow_id, version)
) STRICT;

-- Procedures: what a person did to specimens (W3C PROV: each specimen is an input or an output).
CREATE TABLE procedures (
    id TEXT PRIMARY KEY,{_PROCEDURE_COLUMNS},
    CHECK (status IN ('started', 'done', 'failed', 'cancelled')),
    CHECK (ended_at IS NULL OR ended_at >= started_at),{TYPE_KEYS}
) STRICT;
{history_table("procedures", _PROCEDURE_COLUMNS)}
CREATE TABLE procedure_specimens (
    procedure_id TEXT NOT NULL REFERENCES procedures(id),
    specimen_id TEXT NOT NULL REFERENCES specimens(id),
    role TEXT NOT NULL CHECK (role IN ('input', 'output')),
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (procedure_id, specimen_id)
) STRICT;
CREATE INDEX procedure_specimens_specimen ON procedure_specimens(specimen_id);
-- The task of an acquisition that a procedure is: 1 procedure per task.
CREATE TABLE procedure_acquisitions (
    acquisition_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    procedure_id TEXT NOT NULL UNIQUE REFERENCES procedures(id),
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (acquisition_id, task_id)
) STRICT;
"""
"""The tables of workflows and their steps, and of procedures with their specimens and acquisitions."""


type ProcedureStatus = Literal["started", "done", "failed", "cancelled"]


class ProcedureAcquisition(FrozenModel):
    """The task of an acquisition that a procedure is."""

    acquisition_id: str
    task_id: str
    station_id: str


class Procedure(TypedRow):
    """1 procedure, its specimens, and the task of an acquisition that it is, when it is one."""

    status: ProcedureStatus
    performed_by: str
    performed_by_name: str
    started_at: int
    ended_at: int | None
    inputs: list[str]
    outputs: list[str]
    acquisition: ProcedureAcquisition | None


class NewProcedure(FrozenModel):
    """A procedure to record. ``id`` is made by the caller, so that a request sent twice records it 1 time."""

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
    acquisition: ProcedureAcquisition | None = None


class Workflow(FrozenModel):
    """1 workflow at its newest version: the procedure types of its steps, in order."""

    id: str
    name: str
    version: int
    steps: list[str]


class NewWorkflow(FrozenModel):
    """A workflow to add, or the next version of the workflow with that name: the procedure types of its steps."""

    id: RandomId = Field(default_factory=new_id)
    name: str = Field(min_length=1)
    steps: list[str] = Field(min_length=1)


class Procedures:
    """The procedures of the lab's records in ``database``: reads only."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def get(self, procedure_id: str) -> Procedure | None:
        """The procedure ``procedure_id``, or ``None``."""
        with self._database.transaction() as connection:
            return _procedure(connection, procedure_id)

    def of_specimen(self, specimen_id: str) -> list[Procedure]:
        """The procedures of the specimen ``specimen_id``, oldest first."""
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT p.id FROM procedure_specimens AS s JOIN procedures AS p ON p.id = s.procedure_id "
                "WHERE s.specimen_id = ? AND p.archived_at IS NULL ORDER BY p.started_at, p.id",
                (specimen_id,),
            ).fetchall()
            found = [_procedure(connection, row[0]) for row in rows]
        return [procedure for procedure in found if procedure is not None]


class Workflows:
    """The workflows of the lab's records in ``database``: reads only."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def listed(self) -> list[Workflow]:
        """Every workflow that is not archived, at its newest version, by name."""
        with self._database.transaction() as connection:
            return listed_workflows(connection)

    def next_steps(self, specimen_ids: list[str]) -> dict[str, str]:
        """The procedure type of the next step of each specimen in ``specimen_ids`` that has one: the first step of
        its workflow whose type no done procedure of the specimen has. A specimen without a workflow, or done with
        it, is left out."""
        found: dict[str, str] = {}
        with self._database.transaction() as connection:
            for specimen_id in specimen_ids:
                assigned = connection.execute(
                    "SELECT workflow_id, workflow_version FROM specimen_workflows WHERE specimen_id = ? "
                    "AND archived_at IS NULL ORDER BY created_at",
                    (specimen_id,),
                ).fetchall()
                done = {
                    row[0]
                    for row in connection.execute(
                        "SELECT p.type_id FROM procedure_specimens AS s JOIN procedures AS p ON p.id = s.procedure_id "
                        "WHERE s.specimen_id = ? AND s.role = 'input' AND p.status = 'done' AND p.archived_at IS NULL",
                        (specimen_id,),
                    )
                }
                for workflow_id, version in assigned:
                    steps = _steps(connection, workflow_id, version)
                    if (step := next((step for step in steps if step not in done), None)) is not None:
                        found[specimen_id] = step
                        break
        return found


def record_procedure(connection: sqlite3.Connection, procedure: NewProcedure, by: str) -> Procedure:
    """Record a procedure with its specimens, and the task of an acquisition that it is. Its metadata is checked by
    the type version that it names."""
    for specimen_id in (*procedure.inputs, *procedure.outputs):
        if connection.execute("SELECT 1 FROM specimens WHERE id = ?", (specimen_id,)).fetchone() is None:
            raise NotFoundError(f"No specimen {specimen_id}.")
    if overlap := sorted(set(procedure.inputs) & set(procedure.outputs)):
        raise RejectedError(f"A specimen is an input or an output, not both: {', '.join(overlap)}.")
    own = {
        "status": procedure.status,
        "performed_by": procedure.performed_by,
        "performed_by_name": procedure.performed_by_name,
        "started_at": procedure.started_at,
        "ended_at": procedure.ended_at,
    }
    existing = _procedure(connection, procedure.id)
    if existing is not None and (
        existing.inputs != sorted(procedure.inputs) or existing.outputs != sorted(procedure.outputs)
    ):
        raise RejectedError(f"The id {procedure.id} is taken in procedures.")
    row = _typed.insert(
        connection, "procedures", "procedure", procedure.id, own, procedure.type, procedure.metadata, by
    )
    for role, specimens in (("input", procedure.inputs), ("output", procedure.outputs)):
        for specimen_id in specimens:
            connection.execute(
                "INSERT INTO procedure_specimens (procedure_id, specimen_id, role, change_seq) VALUES (?, ?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                (procedure.id, specimen_id, role, next_change(connection)),
            )
    if (task := procedure.acquisition) is not None:
        connection.execute(
            "INSERT INTO procedure_acquisitions (acquisition_id, task_id, station_id, procedure_id, change_seq) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (task.acquisition_id, task.task_id, task.station_id, procedure.id, next_change(connection)),
        )
    return _procedure_of(connection, row)


def add_workflow(connection: sqlite3.Connection, workflow: NewWorkflow, by: str) -> Workflow:
    """Add a workflow, or the next version of the workflow with the same name when its steps differ."""
    for type_id in workflow.steps:
        latest(connection, type_id, "procedure")
    row = connection.execute(
        "SELECT id FROM workflows WHERE name = ? AND archived_at IS NULL", (workflow.name.strip(),)
    ).fetchone()
    workflow_id = workflow.id if row is None else row[0]
    if row is None:
        connection.execute(
            "INSERT INTO workflows (id, name, created_at, created_by, change_seq) VALUES (?, ?, ?, ?, ?)",
            (workflow_id, workflow.name.strip(), now(), by, next_change(connection)),
        )
    last = connection.execute(
        "SELECT max(version) FROM workflow_versions WHERE workflow_id = ?", (workflow_id,)
    ).fetchone()[0]
    if last is None or _steps(connection, workflow_id, last) != workflow.steps:
        version = (last or 0) + 1
        connection.execute(
            "INSERT INTO workflow_versions (workflow_id, version, created_at, created_by, change_seq) "
            "VALUES (?, ?, ?, ?, ?)",
            (workflow_id, version, now(), by, next_change(connection)),
        )
        for position, type_id in enumerate(workflow.steps, start=1):
            connection.execute(
                "INSERT INTO workflow_steps (workflow_id, version, position, type_id, change_seq) "
                "VALUES (?, ?, ?, ?, ?)",
                (workflow_id, version, position, type_id, next_change(connection)),
            )
    return _workflow(connection, workflow_id)


def listed_workflows(connection: sqlite3.Connection) -> list[Workflow]:
    """Every workflow that is not archived, at its newest version, by name."""
    rows = connection.execute("SELECT id FROM workflows WHERE archived_at IS NULL ORDER BY name COLLATE NOCASE")
    return [_workflow(connection, row[0]) for row in rows.fetchall()]


def assign_workflow(connection: sqlite3.Connection, specimen_id: str, workflow_id: str, by: str) -> None:
    """Put the specimen ``specimen_id`` on the newest version of the workflow ``workflow_id``."""
    if connection.execute("SELECT 1 FROM specimens WHERE id = ?", (specimen_id,)).fetchone() is None:
        raise NotFoundError(f"No specimen {specimen_id}.")
    workflow = _workflow(connection, workflow_id)
    connection.execute(
        "INSERT INTO specimen_workflows (specimen_id, workflow_id, workflow_version, created_at, created_by, "
        "change_seq) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (specimen_id, workflow_id) DO UPDATE SET "
        "workflow_version = excluded.workflow_version, archived_at = NULL, change_seq = excluded.change_seq",
        (specimen_id, workflow_id, workflow.version, now(), by, next_change(connection)),
    )


def _procedure(connection: sqlite3.Connection, procedure_id: str) -> Procedure | None:
    row = _typed.row_of(connection, "procedures", procedure_id)
    return None if row is None else _procedure_of(connection, row)


def _procedure_of(connection: sqlite3.Connection, row: dict[str, Any]) -> Procedure:
    """The procedure of the row ``row``, with its specimens and its acquisition task."""
    procedure_id = row["id"]
    roles = connection.execute(
        "SELECT specimen_id, role FROM procedure_specimens WHERE procedure_id = ? ORDER BY specimen_id",
        (procedure_id,),
    ).fetchall()
    task = connection.execute(
        "SELECT acquisition_id, task_id, station_id FROM procedure_acquisitions WHERE procedure_id = ?",
        (procedure_id,),
    ).fetchone()
    return Procedure.model_validate(
        {
            **row,
            "inputs": [specimen for specimen, role in roles if role == "input"],
            "outputs": [specimen for specimen, role in roles if role == "output"],
            "acquisition": None if task is None else dict(task),
        }
    )


def _workflow(connection: sqlite3.Connection, workflow_id: str) -> Workflow:
    row = connection.execute(
        "SELECT w.id, w.name, max(v.version) FROM workflows AS w JOIN workflow_versions AS v ON v.workflow_id = w.id "
        "WHERE w.id = ? GROUP BY w.id",
        (workflow_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"No workflow {workflow_id}.")
    return Workflow(id=row[0], name=row[1], version=row[2], steps=_steps(connection, row[0], row[2]))


def _steps(connection: sqlite3.Connection, workflow_id: str, version: int) -> list[str]:
    rows = connection.execute(
        "SELECT type_id FROM workflow_steps WHERE workflow_id = ? AND version = ? ORDER BY position",
        (workflow_id, version),
    ).fetchall()
    return [row[0] for row in rows]


__all__ = [
    "PROCEDURES_SQL",
    "NewProcedure",
    "NewWorkflow",
    "Procedure",
    "ProcedureAcquisition",
    "ProcedureStatus",
    "Procedures",
    "Workflow",
    "Workflows",
]
