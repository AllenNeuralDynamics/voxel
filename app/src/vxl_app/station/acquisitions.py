"""Save Station acquisitions and export each revision and its log alongside the images."""

import asyncio
import datetime as dt
import logging
from collections.abc import Callable
from pathlib import Path

from cloudpathlib import S3Path
from vxlib.domain.acquisition import Acquisition, AcquisitionIssueCode
from vxlib.domain.storage import StorageSpec
from vxlib.files import atomic_write
from vxlib.issues import Failure
from vxlib.reactivity import Cell, Readable

from vxl.acquisition import AcquisitionRecorder
from vxl_app.station.db import LogEntry, StationDatabase
from vxl_app.station.logs import LogJournal

logger = logging.getLogger(__name__)

type RootResolver = Callable[[StorageSpec], Path | S3Path]
"""Where a storage request lands on this computer: a folder, or a place in an object store."""


RECORD_FOLDER = ".voxel"
"""The folder in each acquisition's own folder that holds its record files."""


ACQUISITION_FILE = "acquisition.json"


LOG_FILE = "acquisition.log.jsonl"


class StationAcquisitionRecorder(AcquisitionRecorder):
    """Save instrument acquisitions to the Station database and export files alongside the images."""

    def __init__(self, db: StationDatabase, journal: LogJournal, *, resolve_root: RootResolver) -> None:
        self.db = db
        self.journal = journal
        self._resolve_root = resolve_root
        self._newest_acquisition = Cell[Acquisition | None](None)
        self._saving = asyncio.Lock()

    async def initialize(self) -> None:
        """End acquisitions left open by a previous Station and load the newest revision for the feed."""
        failure = Failure(
            code=AcquisitionIssueCode.ACQUISITION_INTERRUPTED, msg="The station stopped while the acquisition ran."
        )
        now = dt.datetime.now(tz=dt.UTC)
        for acquisition in await self.db.read(self.db.acquisitions.unended):
            interrupted = acquisition.ended("interrupted", now, [failure])
            await self.db.write(self.db.logs.close_interrupted, acquisition.id)
            await self.save(interrupted)
            await self._export_log(interrupted)
        await self._newest_acquisition.set(await self.db.read(self.db.acquisitions.newest))

    @property
    def newest_acquisition(self) -> Readable[Acquisition | None]:
        """The newest revision of the acquisition created last, once it is stored and its ``acquisition.json`` is
        written. A revision of an older acquisition does not replace it."""
        return self._newest_acquisition

    async def save(self, acquisition: Acquisition, *, write_file: bool = True) -> None:
        """Save a revision and optionally its file before publishing it to readers.
        Skip old revisions and archived acquisitions."""
        async with self._saving:  # saves end in the order they began, so the file never goes back a revision
            if not await self.db.write(self.db.acquisitions.save, acquisition):
                return
            if write_file:
                text = acquisition.model_dump_json(by_alias=True, indent=2)
                await self._write_beside(acquisition, ACQUISITION_FILE, f"{text}\n")
        newest = self._newest_acquisition.value
        if newest is None or newest.id == acquisition.id or newest.created_at <= acquisition.created_at:
            await self._newest_acquisition.set(acquisition)

    async def started(self, acquisition: Acquisition) -> None:
        """Start the acquisition's log window after the lines logged so far."""
        await self.db.write(self.db.logs.open_window, acquisition.id, await self.journal.mark())

    async def ended(self, acquisition: Acquisition) -> None:
        """End the acquisition's log window after the lines logged so far, and write its lines next to its images. An
        object store cannot add lines to a file, so every line is read first."""
        await self.db.write(self.db.logs.close_window, acquisition.id, await self.journal.mark())
        await self._export_log(acquisition)

    async def _export_log(self, acquisition: Acquisition) -> None:
        entries: list[LogEntry] = []
        while page := await self.db.read(
            self.db.logs.of_acquisition, acquisition.id, after=entries[-1].seq if entries else 0
        ):
            entries += page
        await self._write_beside(acquisition, LOG_FILE, "".join(f"{entry.model_dump_json()}\n" for entry in entries))

    async def _write_beside(self, acquisition: Acquisition, name: str, text: str) -> None:
        """Write the file ``name`` of the acquisition in ``.voxel`` in its own folder. A failure is logged."""
        folder = self._resolve_root(acquisition.storage) / acquisition.folder.as_posix() / RECORD_FOLDER
        try:
            await asyncio.to_thread(_write, folder / name, text)
        except Exception:
            logger.exception(
                "%s of acquisition %s (revision %d) could not be written next to its images",
                name,
                acquisition.id,
                acquisition.revision,
            )


def _write(path: Path | S3Path, text: str) -> None:
    """Write a file whole. On a disk a reader sees the old file or the new one, never a part; an object store replaces
    an object whole."""
    if isinstance(path, S3Path):
        path.write_text(text, encoding="utf-8")
    else:
        atomic_write(path, text)
