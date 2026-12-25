"""Save revisions of a :class:`vxlib.domain.acquisition.Acquisition` while the instrument runs.

The acquisition loop reports progress inside :meth:`AcquisitionRecorder.record` and :meth:`Recording.visit`.
Each block records its start and ends according to how the loop exits.
"""

import asyncio
import datetime as dt
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager

from vxlib.domain.acquisition import (
    SCHEMA,
    Acquisition,
    AcquisitionIssueCode,
    AcquisitionReport,
    AcquisitionResult,
    AcquisitionStatus,
    AcquisitionTask,
    FrameCoverage,
    Image,
    ImageFile,
    ImageFormat,
    ImageReport,
    Name,
    TaskStatus,
    Visit,
    VisitReport,
    VisitResult,
    VisitStatus,
)
from vxlib.domain.storage import ImageLocation
from vxlib.imaging import FrameRange
from vxlib.issues import Failure

from vxl.errors import CaptureError

logger = logging.getLogger(__name__)


PROGRESS_INTERVAL_S = 1.0
"""The shortest time between 2 saved progress reports. The live count goes through the instrument's activity."""


type _VisitChange = Callable[[Visit], Mapping[str, object]]


def _now() -> dt.datetime:
    return dt.datetime.now(tz=dt.UTC)


def _failure(error: BaseException, code: AcquisitionIssueCode, msg: str) -> Failure:
    """The failure that ``error`` gives: a :class:`CaptureError` its own; any other error ``code`` and ``msg``, with
    the error as the cause. A group is 1 error, and the errors in it are in its cause."""
    if isinstance(error, CaptureError):
        return error.failure
    return Failure.from_error(error, code=code, msg=msg)


async def _save_end(save: Awaitable[None], what: str) -> None:
    """Run an ending save so that a 2nd cancel cannot stop it, and so that its own failure never hides the error that
    ended the block. A save that fails leaves the acquisition open; the next station start ends it as interrupted."""
    try:
        await asyncio.shield(save)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("The end of %s could not be saved", what)


class VisitRecording:
    """The record of 1 running visit: what the loop reports while it runs."""

    def __init__(self, run: "Recording", index: int) -> None:
        self._run, self._index = run, index

    @property
    def index(self) -> int:
        return self._index

    async def image_opened(self, camera: str, location: ImageLocation) -> None:
        """Save where ``camera`` writes its image, as soon as it opens it, so no image on storage is missing from the
        record."""

        run = self._run.value
        roots = list(run.roots)
        file = ImageFile.register(location, run.folder, roots)
        visits = list(run.visits)
        visit = visits[self._index]
        image = visit.images()[camera].model_copy(update={"file": file})
        visits[self._index] = visit.with_images({camera: image})
        await self._run.change(roots=roots, visits=visits)

    async def image_closed(self, camera: str) -> None:
        """Save that ``camera``'s writer closed its image with every frame it collected written to its locations."""

        def change(visit: Visit) -> Mapping[str, object]:
            image = visit.images()[camera].model_copy(update={"closed_at": _now()})
            return {"channels": visit.with_images({camera: image}).channels}

        await self._run.change_visit(self._index, change)

    async def frames(self, camera: str, collected: int) -> None:
        """Report the camera's cumulative collected count. Every call updates the in-memory record.
        Progress-only saves to SQLite are throttled across the acquisition and skip the JSON file.
        """

        def change(visit: Visit) -> Mapping[str, object]:
            image = visit.images()[camera].model_copy(update={"frames_collected": collected})
            return {"channels": visit.with_images({camera: image}).channels}

        await self._run.change_visit(self._index, change, save=self._run.progress_due(), write_file=False)

    async def frames_dropped(self, camera: str, dropped: Sequence[FrameRange]) -> None:
        """Replace the camera's dropped ranges with the full list. Report them before leaving the visit
        so its final frame check can account for the gaps.
        """

        def change(visit: Visit) -> Mapping[str, object]:
            image = visit.images()[camera].model_copy(update={"dropped": list(dropped)})
            return {"channels": visit.with_images({camera: image}).channels}

        await self._run.change_visit(self._index, change)


class Recording:
    """The record of 1 running acquisition. Only :meth:`AcquisitionRecorder.record` makes one; only :meth:`visit` runs a
    visit."""

    def __init__(self, recorder: "AcquisitionRecorder", acquisition: Acquisition) -> None:
        self._recorder, self.value = recorder, acquisition
        self._visit_open = False
        self._closed = False
        self._last_progress = 0.0

    def progress_due(self) -> bool:
        """Whether a progress report may be saved now."""
        now = time.monotonic()
        if now - self._last_progress < PROGRESS_INTERVAL_S:
            return False
        self._last_progress = now
        return True

    async def change(self, *, save: bool = True, write_file: bool = True, **changes: object) -> None:
        """Change fields of the acquisition as 1 new revision, and save it unless ``save`` is false."""
        if self._closed:
            raise RuntimeError(f"Acquisition {self.value.id} has ended")
        self.value = self.value.changed(**changes)
        if save:
            await self._recorder.save(self.value, write_file=write_file)

    async def change_visit(
        self, index: int, change: _VisitChange, *, save: bool = True, write_file: bool = True
    ) -> None:
        """Change fields of visit ``index`` as 1 new revision."""
        visits = list(self.value.visits)
        visits[index] = visits[index].model_copy(update=dict(change(visits[index])))
        await self.change(save=save, write_file=write_file, visits=visits)

    async def _end_visit(self, index: int, result: VisitResult, failures: Sequence[Failure] = ()) -> None:
        await self.change_visit(index, lambda _: {"ended_at": _now(), "result": result, "failures": list(failures)})

    @asynccontextmanager
    async def visit(self, index: int) -> AsyncGenerator[VisitRecording]:
        """Run visit ``index`` inside the block. Leaving it normally completes the visit, or fails it when a camera
        misses frames; a cancel cancels it; any other error fails it. A failure goes on up and ends the acquisition."""
        if self._visit_open:
            raise RuntimeError("A visit is already open")
        await self.change_visit(index, lambda _: {"started_at": _now()})
        self._visit_open = True
        what = f"visit {index} of acquisition {self.value.id}"
        try:
            yield VisitRecording(self, index)
        except asyncio.CancelledError:
            await _save_end(self._end_visit(index, "cancelled"), what)
            raise
        except BaseException as error:
            failure = _failure(error, AcquisitionIssueCode.ACQUISITION_VISIT_FAILED, f"Volume {index} failed.")
            await _save_end(self._end_visit(index, "failed", [failure]), what)
            raise
        else:
            if missing := self.value.visits[index].missing():
                failure = Failure(
                    code=AcquisitionIssueCode.ACQUISITION_FRAMES_MISSING,
                    msg=f"Frames missing: {missing}.",
                    loc=(*missing,),
                )
                await _save_end(self._end_visit(index, "failed", [failure]), what)
                raise CaptureError(failure)
            await self._end_visit(index, "completed")
        finally:
            self._visit_open = False

    def close(self) -> None:
        """Refuse every later change."""
        self._closed = True


class AcquisitionRecorder(ABC):
    """Saves each acquisition while it runs. A subclass says where: the station's records, or a list in a test."""

    @abstractmethod
    async def save(self, acquisition: Acquisition, *, write_file: bool = True) -> None:
        """Save 1 revision of ``acquisition``. ``write_file`` false: a progress report, which may skip the files next
        to the images."""

    @abstractmethod
    async def started(self, acquisition: Acquisition) -> None:
        """The first revision of ``acquisition`` is saved, and the acquisition is about to start. A cancel while it
        runs makes it run again before :meth:`ended`, so it must be safe to repeat."""

    @abstractmethod
    async def ended(self, acquisition: Acquisition) -> None:
        """The last revision of ``acquisition`` is saved: it has its result."""

    @asynccontextmanager
    async def record(self, acquisition: Acquisition) -> AsyncGenerator[Recording]:
        """Save ``acquisition`` and run it inside the block. Leaving the block ends it: completed, cancelled, or
        failed with the error; a cancel or an error while it starts ends it the same way. Each visit that never
        started is skipped, and :meth:`ended` runs 1 time, after :meth:`started`."""
        run = Recording(self, acquisition)
        has_started = False

        async def end(result: AcquisitionResult, failures: Sequence[Failure] = ()) -> None:
            run.value = run.value.ended(result, _now(), failures)
            await self.save(run.value)
            if not has_started:  # it ended before started() ran, or while it ran
                await self.started(run.value)
            await self.ended(run.value)

        what = f"acquisition {acquisition.id}"
        try:
            await self.save(acquisition)
            await self.started(acquisition)
            has_started = True
            await run.change(started_at=_now())
            yield run
        except asyncio.CancelledError:
            await _save_end(end("cancelled"), what)
            raise
        except BaseException as error:
            # A failed visit ends the acquisition, and its error is already on the visit.
            if any(visit.result == "failed" for visit in run.value.visits):
                await _save_end(end("failed"), what)
                raise
            failure = _failure(error, AcquisitionIssueCode.ACQUISITION_FAILED, "The acquisition failed.")
            await _save_end(end("failed", [failure]), what)
            raise
        else:
            await end("completed")
        finally:
            run.close()


__all__ = [
    "PROGRESS_INTERVAL_S",
    "SCHEMA",
    "Acquisition",
    "AcquisitionIssueCode",
    "AcquisitionRecorder",
    "AcquisitionReport",
    "AcquisitionResult",
    "AcquisitionStatus",
    "AcquisitionTask",
    "FrameCoverage",
    "Image",
    "ImageFile",
    "ImageFormat",
    "ImageReport",
    "Name",
    "Recording",
    "TaskStatus",
    "Visit",
    "VisitRecording",
    "VisitReport",
    "VisitResult",
    "VisitStatus",
]
