"""A hub's records, ``hub/records.sqlite3``, and a station's replica of them: the 1 way to open, read, change,
replicate and watch the hub's data. Each entity of the file is 1 attribute, defined in its Hub module.

- :class:`HubDatabase` is the hub's own file. It is the only writer of the hub's data: the hub's server changes it, for
  the hub's windows, for ``vxl hub``, and for each request from a station's outbox.
- :class:`HubReplica` is a station's replica of a hub on another computer, ``cache/hub/records.sqlite3``. It
  has the read-only form of each entity.

Both run an entity's plain calls with :meth:`~HubDatabase.read`, and tell their listeners when the file changes
(:attr:`~HubDatabase.changes`)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from vxlib.domain.machine import cache_dir, hub_dir
from vxlib.issues import RejectedError
from vxlib.sqlite import ConstraintError, Database, DatabaseSchema

from vxl_app.db.base import (
    OPERATIONS_SQL,
    RECORDS,
    REPLICATION_SQL,
    Records,
    RecordsReader,
    change_triggers,
)
from vxl_app.db.replication import Page, PageRequest, ReplicatedTable, ReplicatedTables, TableCursors
from vxl_app.hub import SeedRow
from vxl_app.hub.acquisitions import ACQUISITIONS_SQL, Acquisitions, AcquisitionsReader
from vxl_app.hub.folder_layouts import (
    FOLDER_LAYOUTS_SEED,
    FOLDER_LAYOUTS_SQL,
    FolderLayouts,
    FolderLayoutsReader,
)
from vxl_app.hub.metadata_types import METADATA_SEED, METADATA_SQL, MetadataTypes, MetadataTypesReader
from vxl_app.hub.people import PEOPLE_SQL, People, PeopleReader
from vxl_app.hub.procedures import PROCEDURES_SQL, Procedures, ProceduresReader
from vxl_app.hub.samples import SAMPLES_SQL, Samples, SamplesReader
from vxl_app.hub.stations import STATIONS_SQL, HubStations
from vxl_app.hub.stores import STORES_SQL, Stores, StoresReader
from vxl_app.settings import HubComputer, HubSettings, StationComputer


class HubDatabase(Records):
    """The hub's own records at ``path``: every entity, with every read and every change."""

    def __init__(self, path: Path) -> None:
        database = Database(path, HUB_RECORDS_SCHEMA)
        super().__init__(database)
        self.metadata_types = MetadataTypes(database)
        self.folder_layouts = FolderLayouts(database)
        self.stores = Stores(database)
        self.people = People(database)
        self.samples = Samples(database)
        self.procedures = Procedures(database)
        self.acquisitions = Acquisitions(database)
        self.stations = HubStations(database)

    async def write[**P, T](self, change: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        """Run ``change(*args)`` as 1 transaction on the file's writer thread, then tell the listeners. A change that
        does not fit the records, such as a name in use, raises :class:`RejectedError`."""
        try:
            return await super().write(change, *args, **kwargs)
        except ConstraintError as error:
            raise RejectedError("The change does not fit the hub's records.") from error

    async def cursors(self) -> TableCursors:
        return await self.read(HUB_RECORD_TABLES.cursors, self.database)

    async def replication_page(self, request: PageRequest) -> Page:
        return await self.read(HUB_RECORD_TABLES.page, self.database, request)


class HubReplica(RecordsReader):
    """A station's replica of the records of a hub on another computer, at ``path``: every entity, with its reads. It
    takes pages of the hub's tables; nothing else writes it. Rows of another hub start the replica again. It is safe to
    delete: it is replicated again. The hub checked every link, and a parent row that changed after its child comes in
    a later page, so the replica does not check links."""

    def __init__(self, path: Path) -> None:
        database = Database(path, HUB_RECORDS_SCHEMA, foreign_keys=False)
        super().__init__(database)
        self.metadata_types = MetadataTypesReader(database)
        self.folder_layouts = FolderLayoutsReader(database)
        self.stores = StoresReader(database)
        self.people = PeopleReader(database)
        self.samples = SamplesReader(database)
        self.acquisitions = AcquisitionsReader(database)
        self.procedures = ProceduresReader(database)

    async def replicated(self) -> tuple[str, dict[str, int]]:
        """The id of the hub that the replica has, and where the replica is in each table."""
        return await self.read(HUB_RECORD_TABLES.replicated, self.database)

    async def write_page(self, source_id: str, table: str, rows: list[dict[str, Any]]) -> None:
        """Write 1 page of ``table`` of the hub ``source_id`` over the replica, and move the replica's cursor. Raises
        :class:`ValueError` for a table that is not replicated, and :class:`sqlite3.Error` for a row that does not
        fit."""

        def write() -> None:
            HUB_RECORD_TABLES.write_page(self.database, source_id, table, rows)
            self.database.execute("UPDATE counters SET value = value + 1 WHERE name = 'changes'")

        await self.database.write(write)
        await self._changed()


type HubReader = HubDatabase | HubReplica
"""The hub's records that a computer reads: the hub's own, or a station's replica. Both have the same reads."""


def hub_records_path(settings: StationComputer | HubComputer) -> Path:
    """The local Hub records, or the Station's cache of a remote Hub."""
    return (hub_dir() if isinstance(settings.hub, HubSettings) else cache_dir() / "hub") / RECORDS


def hub_database(settings: StationComputer | HubComputer) -> HubReader:
    """The hub's records that this computer uses: its own hub's, or its replica of the hub at the address in
    ``settings``. Call it 1 time, in the process of ``vxl start``."""
    path = hub_records_path(settings)
    return HubDatabase(path) if isinstance(settings.hub, HubSettings) else HubReplica(path)


HUB_RECORD_TABLES = ReplicatedTables(
    ReplicatedTable("people"),
    ReplicatedTable("person_merges", key=("person_id",)),
    ReplicatedTable("metadata_schemas", key=("hash",)),
    ReplicatedTable("types"),
    ReplicatedTable("type_versions", key=("type_id", "version")),
    ReplicatedTable("folder_layouts"),
    ReplicatedTable("samples"),
    ReplicatedTable("samples_history", key=("id", "revision")),
    ReplicatedTable("sample_parents", key=("sample_id", "parent_id")),
    ReplicatedTable("station_procedure_types", key=("station_id", "type_id")),
    ReplicatedTable("procedures"),
    ReplicatedTable("procedures_history", key=("id", "revision")),
    ReplicatedTable("procedure_samples", key=("procedure_id", "sample_id")),
    ReplicatedTable("acquisitions"),
    ReplicatedTable("locations"),
    ReplicatedTable("procedure_acquisitions", key=("acquisition_id", "task_id")),
    ReplicatedTable("stores", key=("name",)),
    ReplicatedTable("store_roots", key=("store_name", "label")),
)
"""The tables that a station on another computer replicates from its hub's records, parents before children. Never the
hub's stations, join codes or journal."""


def _seed(rows: list[SeedRow]) -> str:
    """The built-in rows, the same on every computer: the same ids, times and change numbers, as they are added in
    this order."""
    # SQL text: table and column names come from the entities only, and each value is a built-in row's
    return "".join(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(map(_literal, values))});\n"  # noqa: S608
        for table, columns, values in rows
    )


def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


HUB_RECORDS_SCHEMA = DatabaseSchema(
    application_id=0x56584C48,  # ASCII "VXLH"
    sql=REPLICATION_SQL
    + OPERATIONS_SQL
    + FOLDER_LAYOUTS_SQL
    + STORES_SQL
    + PEOPLE_SQL
    + METADATA_SQL
    + SAMPLES_SQL
    + ACQUISITIONS_SQL
    + PROCEDURES_SQL
    + STATIONS_SQL
    + change_triggers("operations", *(table.name for table in HUB_RECORD_TABLES))
    + _seed([*FOLDER_LAYOUTS_SEED, *METADATA_SEED]),
)
"""``hub/records.sqlite3``, and a station's replica of it (``cache/hub/records.sqlite3``): the tables and the built-in
rows."""


__all__ = [
    "HUB_RECORDS_SCHEMA",
    "HUB_RECORD_TABLES",
    "HubDatabase",
    "HubReader",
    "HubReplica",
    "hub_database",
    "hub_records_path",
]
