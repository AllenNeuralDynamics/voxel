"""The station's records: its acquisitions, its log and its journal, in 1 database file. :class:`StationRecords` is
the :class:`~vxl_core.acquisition.AcquisitionRecorder` of the station's instruments."""

import logging
from pathlib import Path
from uuid import UUID

from vxl_core.acquisition import Acquisition, AcquisitionRecorder
from vxl_core.files import Database, DatabaseSchema

from vxl.operations import OPERATIONS_SQL, OperationJournal
from vxl.replication import REPLICATION_SQL, ReplicatedTable, database_id, identify
from vxl.station.acquisitions import ACQUISITIONS_SQL, AcquisitionStore, RootResolver
from vxl.station.logs import LOGS_SQL, LogEntry, LogJournal

logger = logging.getLogger(__name__)


_LOG_PAGE_LINES = 10_000
"""How many log lines 1 read of an acquisition's log window takes."""


class StationRecords(AcquisitionRecorder):
    """The records of a station, in the SQLite file at ``path``. ``resolve_root`` gives where an acquisition's storage
    lands on this computer, for the files written next to its images. It records each acquisition with the lines that
    the station logged while it ran."""

    def __init__(
        self,
        path: Path | str,
        *,
        resolve_root: RootResolver,
        timeout_s: float = 5.0,
        log_queue_size: int = 2048,
    ) -> None:
        self._database = open_records(path, timeout_s=timeout_s)
        self._acquisitions = AcquisitionStore(self._database, resolve_root=resolve_root)
        self._logs = LogJournal(self._database, capture_queue_size=log_queue_size)
        self._operations = OperationJournal(self._database)
        with self._database.transaction() as connection:
            self._database_id = database_id(connection)

    @property
    def acquisitions(self) -> AcquisitionStore:
        """The acquisitions of the station."""
        return self._acquisitions

    @property
    def logs(self) -> LogJournal:
        """The log lines of the station."""
        return self._logs

    @property
    def operations(self) -> OperationJournal:
        """The operations that windows asked of the station."""
        return self._operations

    @property
    def database_id(self) -> str:
        """The id given to this database when it was made."""
        return self._database_id

    @property
    def path(self) -> Path:
        """The database file."""
        return self._database.path

    async def _write_log(self, acquisition_id: UUID) -> None:
        """Write every line of the acquisition's log window as its log file. S3 cannot add lines to a file, so every
        page is read first."""
        entries: list[LogEntry] = []
        while page := await self._logs.for_acquisition(
            acquisition_id, after_seq=entries[-1].seq if entries else 0, limit=_LOG_PAGE_LINES
        ):
            entries += page
        await self._acquisitions.write_log(acquisition_id, entries)

    async def save(self, acquisition: Acquisition, *, write_file: bool = True) -> None:
        """Save 1 revision of ``acquisition`` in the station's records, and write its ``acquisition.json`` unless
        ``write_file`` is false."""
        await self._acquisitions.save(acquisition, write_file=write_file)

    async def started(self, acquisition: Acquisition) -> None:
        """Open the acquisition's log window."""
        await self._logs.open_acquisition_window(acquisition.id)

    async def ended(self, acquisition: Acquisition) -> None:
        """Close the acquisition's log window, and write its lines next to the images."""
        await self._logs.close_acquisition_window(acquisition.id)
        await self._write_log(acquisition.id)


RECORDS_SCHEMA = DatabaseSchema(
    name="Voxel records",
    application_id=0x56584C41,  # ASCII "VXLA": the records of the new station, not the legacy "VXLR"
    migrations=(REPLICATION_SQL + ACQUISITIONS_SQL + LOGS_SQL + OPERATIONS_SQL,),
)

STATION_RECORD_TABLES = (
    ReplicatedTable("operations", key=("seq",)),
    ReplicatedTable("acquisitions"),
    ReplicatedTable("logs", key=("seq",), counter="seq"),
)
"""The tables that the lab copies from each station's records. A log line never changes, so its own ``seq`` orders
it."""


def open_records(path: Path | str, *, timeout_s: float = 5.0) -> Database:
    """Open the records file at ``path``, and give it its database id when it is new."""
    return identify(Database(path, RECORDS_SCHEMA, timeout_s=timeout_s))
