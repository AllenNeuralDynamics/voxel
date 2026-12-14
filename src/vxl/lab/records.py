"""A lab's records, and a station's copy of them: the 1 way to open, read, change, copy and watch the lab's data.

- :class:`LabRecordsReader` reads, and tells its listeners when the file changes (:attr:`~LabRecordsReader.changes`).
  The station service holds 1.
- :class:`LabRecords` is the lab's own file, ``lab/records.sqlite3``. It is the only writer of the lab's data: the
  lab service changes it, for the lab app, for ``vxl lab``, and for each request from a station's outbox.
- :class:`LabRecordsCopy` is a station's copy of a lab on another computer, ``cache/lab/records.sqlite3``. It only takes
  pages of the lab's tables, in the order of their change numbers. It is safe to delete: it is copied again.

:func:`lab_records` makes the 1 of them that this computer uses, 1 time, in the ``vxl start`` process."""

import asyncio
import sqlite3
from collections.abc import Callable, Collection, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from vxl_core.errors import RejectedError
from vxl_core.files import Database, DatabaseSchema
from vxl_core.machine import cache_dir, voxel_home
from vxl_core.metadata import MetadataSchema
from vxl_core.storage import FolderLayout
from vxlib.reactivity import Cell, Readable

from vxl.lab import metadata, people, projects, stores
from vxl.lab._typed import TypedRowChange, archive
from vxl.lab.export import ImportedItem, LabExport, Section, apply_import, read_export
from vxl.lab.metadata import METADATA_SEED, METADATA_SQL, MetadataRegistry, MetadataType
from vxl.lab.people import PEOPLE_SQL, NewPerson, People, Person, PersonChange
from vxl.lab.procedures import (
    PROCEDURES_SQL,
    NewProcedure,
    NewWorkflow,
    Procedure,
    Procedures,
    Workflow,
    Workflows,
    add_workflow,
    assign_workflow,
    record_procedure,
)
from vxl.lab.projects import (
    PROJECTS_SEED,
    PROJECTS_SQL,
    Experiment,
    Experiments,
    FolderLayouts,
    NewExperiment,
    NewFolderLayout,
    NewProject,
    NewSpecimen,
    Project,
    Projects,
    Specimen,
    Specimens,
)
from vxl.lab.stations import STATIONS_SQL, LabStations
from vxl.lab.stores import STORES_SQL, Store, Stores
from vxl.operations import OPERATIONS_SQL
from vxl.replication import (
    REPLICATION_SQL,
    ReplicatedTable,
    clear_rows,
    database_id,
    identify,
    move_replica_cursor,
    read_page,
    replica_cursors,
    source_cursors,
    write_rows,
)
from vxl.settings import LabSettings, VoxelSettings

type ChangedTable = Literal["projects", "experiments", "specimens", "procedures"]
"""A table of typed rows, which a change or an archive names."""


class LabRecordsReader:
    """The lab's records at ``path``: every read, and :attr:`changes`. Each read is 1 transaction of its own."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.database = identify(Database(path, LAB_RECORDS_SCHEMA))
        self.metadata = MetadataRegistry(self.database)
        self.people = People(self.database)
        self.projects = Projects(self.database)
        self.experiments = Experiments(self.database)
        self.specimens = Specimens(self.database)
        self.workflows = Workflows(self.database)
        self.procedures = Procedures(self.database)
        self.folder_layouts = FolderLayouts(self.database)
        self.stores = Stores(self.database)
        self._changes = Cell[int](self._counter())

    @property
    def changes(self) -> Readable[int]:
        """The file's change counter: it moves on with every change, so a listener reads again."""
        return self._changes

    def export(self, sections: Collection[Section]) -> LabExport:
        """The lab file of the records, with the items of ``sections`` (see :mod:`vxl.lab.export`)."""
        with self.database.transaction() as connection:
            return read_export(connection, sections)

    def database_id(self) -> str:
        """The id of the lab's records. A copy has the id of the lab it copies."""
        with self.database.transaction() as connection:
            return database_id(connection)

    async def _changed(self) -> None:
        """Tell the listeners that the file changed."""
        await self._changes.set(await asyncio.to_thread(self._counter))

    def _counter(self) -> int:
        with self.database.transaction() as connection:
            return int(connection.execute("SELECT value FROM counters WHERE name = 'changes'").fetchone()[0])


class LabRecords(LabRecordsReader):
    """The lab's own records at ``path``, and its stations. Each change is 1 transaction, in a worker thread, and
    then tells the listeners."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.stations = LabStations(self.database)

    def cursors(self) -> dict[str, int]:
        """Where each of the tables that a station copies is: its largest change number."""
        with self.database.transaction() as connection:
            return source_cursors(connection, LAB_RECORD_TABLES)

    def page(self, table: str, after: int, limit: int) -> list[dict[str, Any]]:
        """The rows of ``table`` (1 of :data:`LAB_RECORD_TABLES`) after ``after``, for a copy.
        Raises :class:`ValueError` for another table."""
        copied = _LAB_TABLES.get(table)
        if copied is None:
            raise ValueError(f"{table} is not a table that a station copies")
        with self.database.transaction() as connection:
            return read_page(connection, copied, after, limit)

    async def import_schema(self, schema: MetadataSchema, by: str) -> tuple[MetadataType, bool]:
        """Add ``schema`` to the registry: its type, found by kind and title or made, and its next version when the
        text is new. Give back the type and whether a version was added."""
        return await self._write(lambda connection: metadata.import_schema(connection, schema, by))

    async def link_station(self, station_id: str, type_id: str, by: str) -> None:
        """Make a station offer a procedure type."""
        await self._write(lambda connection: metadata.link_station(connection, station_id, type_id, by))

    async def unlink_station(self, station_id: str, type_id: str) -> None:
        """Make a station no longer offer a procedure type."""
        await self._write(lambda connection: metadata.unlink_station(connection, station_id, type_id))

    async def add_person(self, person: NewPerson, by: str) -> Person:
        """Add a person. The same id sent twice adds them 1 time."""
        return await self._write(lambda connection: people.add(connection, person, by))

    async def change_person(self, person_id: str, change: PersonChange) -> Person:
        """Rename a person, give them another role, or mark that they left or came back."""
        return await self._write(lambda connection: people.change(connection, person_id, change))

    async def merge_person(self, person_id: str, into: str, by: str) -> Person:
        """Make 2 people 1: ``person_id`` is ``into`` now."""
        return await self._write(lambda connection: people.merge(connection, person_id, into, by))

    async def unmerge_person(self, person_id: str) -> Person:
        """Make a merged person their own person again."""
        return await self._write(lambda connection: people.unmerge(connection, person_id))

    async def add_folder_layout(self, layout: NewFolderLayout, by: str) -> FolderLayout:
        """Add a folder layout."""
        return await self._write(lambda connection: projects.add_layout(connection, layout, by))

    async def add_project(self, project: NewProject, by: str) -> Project:
        """Add a project."""
        return await self._write(lambda connection: projects.add_project(connection, project, by))

    async def add_experiment(self, experiment: NewExperiment, by: str) -> Experiment:
        """Add an experiment to a project."""
        return await self._write(lambda connection: projects.add_experiment(connection, experiment, by))

    async def add_specimen(self, specimen: NewSpecimen, by: str) -> Specimen:
        """Add a specimen to an experiment."""
        return await self._write(lambda connection: projects.add_specimen(connection, specimen, by))

    async def change_row(self, table: ChangedTable, row_id: str, change: TypedRowChange, by: str) -> dict[str, Any]:
        """Change the name or the metadata of a project, an experiment, a specimen or a procedure."""
        return await self._write(lambda connection: projects.change_row(connection, table, row_id, change, by))

    async def archive_row(self, table: ChangedTable, row_id: str, by: str) -> dict[str, Any]:
        """Archive a project, an experiment, a specimen or a procedure: it stays, and lists leave it out."""
        return await self._write(lambda connection: archive(connection, table, row_id, by))

    async def add_workflow(self, workflow: NewWorkflow, by: str) -> Workflow:
        """Add a workflow, or its next version."""
        return await self._write(lambda connection: add_workflow(connection, workflow, by))

    async def assign_workflow(self, specimen_id: str, workflow_id: str, by: str) -> None:
        """Put a specimen on the newest version of a workflow."""
        await self._write(lambda connection: assign_workflow(connection, specimen_id, workflow_id, by))

    async def record_procedure(self, procedure: NewProcedure, by: str) -> Procedure:
        """Record a procedure, its specimens, and the task of an acquisition that it is."""
        return await self._write(lambda connection: record_procedure(connection, procedure, by))

    async def import_file(self, file: LabExport, by: str) -> list[ImportedItem]:
        """Add each item of the lab file ``file`` that is new, and change each item that differs, in 1 transaction.
        Give back what it did with each item (see :mod:`vxl.lab.export`)."""
        return await self._write(lambda connection: apply_import(connection, file, by))

    async def preview_import(self, file: LabExport, by: str) -> list[ImportedItem]:
        """What :meth:`import_file` would do with ``file``. It changes nothing."""

        def preview(connection: sqlite3.Connection) -> list[ImportedItem]:
            done = apply_import(connection, file, by)
            connection.rollback()
            return done

        return await self._write(preview)

    async def set_store(self, store: Store, by: str) -> Store:
        """Add a store, or make the store of that name what ``store`` says."""
        return await self._write(lambda connection: stores.set_store(connection, store, by))

    async def join(self, code: str, station_id: str, host: str, version: str) -> str | None:
        """Let a station join with a join code: its new token, or ``None`` (see :meth:`LabStations.join`)."""
        token = await asyncio.to_thread(self.stations.join, code, station_id, host, version)
        await self._changed()
        return token

    async def add_local(self, station_id: str, name: str) -> None:
        """Add the station on the lab's own computer (see :meth:`LabStations.add_local`)."""
        await asyncio.to_thread(self.stations.add_local, station_id, name)
        await self._changed()

    async def _write[T](self, change: Callable[[sqlite3.Connection], T]) -> T:
        def run() -> T:
            with self.database.transaction() as connection:
                return change(connection)

        try:
            return await asyncio.to_thread(run)
        except sqlite3.IntegrityError as error:  # such as a name in use: the request does not fit the records
            raise RejectedError("The change does not fit the lab's records.") from error
        finally:
            await self._changed()


class LabRecordsCopy(LabRecordsReader):
    """A station's copy of the records of a lab on another computer, at ``path``. It takes pages of the lab's
    tables; nothing else writes it. Rows of another lab start the copy again."""

    def copied(self) -> tuple[str, dict[str, int]]:
        """The id of the lab that the copy has, and where the copy is in each table."""
        with self.database.transaction() as connection:
            source = database_id(connection)
            return source, replica_cursors(connection, source, LAB_RECORD_TABLES)

    async def write_page(self, source_id: str, table: str, rows: list[dict[str, Any]]) -> None:
        """Write 1 page of ``table`` of the lab ``source_id`` over the copy, and move the copy's cursor. Raises
        :class:`ValueError` for a table that is not copied, and :class:`sqlite3.Error` for a row that does not fit."""
        copied = _LAB_TABLES.get(table)
        if copied is None:
            raise ValueError(f"{table} is not a table that a station copies")

        def write() -> None:
            # The lab checked every link. A parent row that changed after its child comes in a later page, so the
            # copy does not check links while it catches up.
            with self._unlinked() as connection:
                if database_id(connection) != source_id:
                    for each in LAB_RECORD_TABLES:
                        clear_rows(connection, each)
                    connection.execute("DELETE FROM replica_cursors")
                    connection.execute("UPDATE identity SET database_id = ?", (source_id,))
                if rows:
                    write_rows(connection, copied, rows)
                    move_replica_cursor(connection, source_id, copied, max(int(row[copied.counter]) for row in rows))
                connection.execute("UPDATE counters SET value = value + 1 WHERE name = 'changes'")

        await asyncio.to_thread(write)
        await self._changed()

    @contextmanager
    def _unlinked(self) -> Generator[sqlite3.Connection]:
        connection = self.database.connect()
        try:
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("BEGIN IMMEDIATE")
            yield connection
        except BaseException:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()


def lab_folder() -> Path:
    """The lab's own folder in the Voxel home, with ``records.sqlite3``. Its copies of the stations' records are under
    ``stations/`` (:func:`vxl.settings.station_dir`)."""
    return voxel_home() / "lab"


def lab_copy_folder() -> Path:
    """Where a station keeps its copy of a lab on another computer: under the Voxel home's ``cache/``."""
    return cache_dir() / "lab"


def lab_records(settings: VoxelSettings) -> LabRecords | LabRecordsCopy:
    """The lab's records that this computer uses: its own lab's, or its copy of the lab at the address in
    ``settings``. Call it 1 time, in the process of ``vxl start``. Raises :class:`ValueError` for a computer without
    a lab (one with nodes)."""
    if isinstance(settings.lab, LabSettings):
        return LabRecords(lab_folder() / "records.sqlite3")
    if isinstance(settings.lab, str):
        return LabRecordsCopy(lab_copy_folder() / "records.sqlite3")
    raise ValueError("This computer has no lab: voxel.yaml has nodes.")


LAB_RECORD_TABLES = (
    ReplicatedTable("people"),
    ReplicatedTable("person_merges", key=("person_id",)),
    ReplicatedTable("metadata_schemas", key=("hash",)),
    ReplicatedTable("types"),
    ReplicatedTable("type_versions", key=("type_id", "version")),
    ReplicatedTable("folder_layouts"),
    ReplicatedTable("projects"),
    ReplicatedTable("projects_history", key=("id", "revision")),
    ReplicatedTable("experiments"),
    ReplicatedTable("experiments_history", key=("id", "revision")),
    ReplicatedTable("specimens"),
    ReplicatedTable("specimens_history", key=("id", "revision")),
    ReplicatedTable("specimen_parents", key=("specimen_id", "parent_id")),
    ReplicatedTable("workflows"),
    ReplicatedTable("workflow_versions", key=("workflow_id", "version")),
    ReplicatedTable("workflow_steps", key=("workflow_id", "version", "position")),
    ReplicatedTable("specimen_workflows", key=("specimen_id", "workflow_id")),
    ReplicatedTable("station_procedure_types", key=("station_id", "type_id")),
    ReplicatedTable("procedures"),
    ReplicatedTable("procedures_history", key=("id", "revision")),
    ReplicatedTable("procedure_specimens", key=("procedure_id", "specimen_id")),
    ReplicatedTable("procedure_acquisitions", key=("acquisition_id", "task_id")),
    ReplicatedTable("stores", key=("name",)),
    ReplicatedTable("store_roots", key=("store_name", "label")),
)
"""The tables that a station on another computer copies from its lab's records, parents before children. Never the
lab's stations, join codes or journal."""

_LAB_TABLES = {table.name: table for table in LAB_RECORD_TABLES}


def _seed(rows: list[tuple[str, tuple[str, ...], tuple[Any, ...]]]) -> str:
    """The built-in rows, the same on every computer: the same ids, times and change numbers."""
    # SQL text: table and column names come from this package only, and each value is a built-in row's
    lines = [
        f"INSERT INTO {table} ({', '.join((*columns, 'change_seq'))}) "  # noqa: S608
        f"VALUES ({', '.join(_literal(value) for value in (*values, seq))});"
        for seq, (table, columns, values) in enumerate(rows, start=1)
    ]
    lines.append(f"UPDATE counters SET value = {len(rows)} WHERE name = 'changes';")  # noqa: S608
    return "\n".join(lines) + "\n"


def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


LAB_RECORDS_SCHEMA = DatabaseSchema(
    name="Voxel lab records",
    application_id=0x56584C4C,  # ASCII "VXLL"
    migrations=(
        REPLICATION_SQL
        + OPERATIONS_SQL
        + PEOPLE_SQL
        + METADATA_SQL
        + PROJECTS_SQL
        + PROCEDURES_SQL
        + STORES_SQL
        + STATIONS_SQL
        + _seed([*METADATA_SEED, *PROJECTS_SEED]),
    ),
)
"""``lab/records.sqlite3``, and a station's copy of it (``cache/lab/records.sqlite3``): the tables of each part, in the
order of their links, and the built-in rows."""


__all__ = [
    "LAB_RECORDS_SCHEMA",
    "LAB_RECORD_TABLES",
    "ChangedTable",
    "LabRecords",
    "LabRecordsCopy",
    "LabRecordsReader",
    "lab_copy_folder",
    "lab_folder",
    "lab_records",
]
