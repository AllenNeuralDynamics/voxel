"""The record of an acquisition: what it ran and how each of its visits went, and how it is recorded while it runs.

The acquisition loop is the only code that changes an acquisition. :meth:`AcquisitionRecorder.record` and
:meth:`Recording.visit` are context managers. Each sets its start when the block begins, and its end from how the block
ends: a normal exit completes, a cancel cancels, and any other error fails and goes on up. The loop never names a
status. Each change is 1 new revision, which the recorder saves.

Records track frame collection and writer closure separately. :meth:`Acquisition.for_readers` is the form of
``acquisition.json``, with the statuses and visit progress derived from those facts."""

import asyncio
import datetime as dt
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, JsonValue, model_validator
from vxlib.imaging.writer import FrameRange
from vxlib.issues import Failure, IssueCode
from vxlib.schema import FrozenModel
from vxlib.vector import Transform

from vxl_core.errors import CaptureError
from vxl_core.storage import ImageLocation, LocationStatus, StorageSpec

logger = logging.getLogger(__name__)


OperatorId = Annotated[str, Field(pattern=r"^([abcdefgh][0123456789abcdefghjkmnpqrstvwxyz]{25}|computer:.+)$")]
"""Who asked for an operation: a person's id, or ``computer:<user>`` for a call that names no person, such as a script
on the computer."""


class Operator(FrozenModel):
    """Who asked for an operation: its ``id`` (see :data:`OperatorId`), and the ``name`` that a person reads."""

    id: OperatorId
    name: str = Field(min_length=1)


SCHEMA = "voxel.acquisition/1"
"""The name and major version of the public form. A change that breaks a reader gets a new major version."""


type Name = Annotated[str, Field(min_length=1)]


type VisitResult = Literal["completed", "failed", "cancelled", "interrupted", "skipped"]
"""How a visit ended. ``interrupted``: the station stopped while it ran. ``skipped``: the acquisition ended before it
started."""


type AcquisitionResult = Literal["completed", "failed", "cancelled", "interrupted"]
"""How an acquisition ended. ``interrupted``: the station stopped while it ran."""


class AcquisitionStatus(StrEnum):
    """Where an acquisition is: its result once it ended."""

    PREPARING = "preparing"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class VisitStatus(StrEnum):
    """Where a visit is: its result once it ended."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    SKIPPED = "skipped"


class ImageStatus(StrEnum):
    """How many of an image's frames the camera collected. ``partial``: some, before its visit ended. ``gaps``: every
    frame was collected or dropped, and some were dropped. Whether the frames reached storage is the status of the
    image's location (:meth:`Visit.location_status`)."""

    PENDING = "pending"
    COLLECTING = "collecting"
    COMPLETED = "completed"
    GAPS = "gaps"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"


class ImageFormat(StrEnum):
    """How an image is stored."""

    OME_ZARR = "ome-zarr"


class Image(FrozenModel):
    """One camera's image during a visit. Axis 0 of ``transform`` counts planned frames,
    and the transform locates pixel centers in specimen µm. ``frames_collected`` counts
    frames accepted into writer memory. ``dropped`` records inclusive frame ranges.
    ``closed_at`` records a successful writer close, including for a partial image.
    """

    format: ImageFormat = ImageFormat.OME_ZARR
    transform: Transform
    locations: list[ImageLocation] = Field(default_factory=list)
    frames_collected: int = Field(default=0, ge=0)
    dropped: list[FrameRange] = Field(default_factory=list)
    closed_at: AwareDatetime | None = None

    @property
    def frames_total(self) -> int:
        """The frames planned."""
        return self.transform.shape[0]

    @property
    def frames_dropped(self) -> int:
        return sum(frames.count for frames in self.dropped)


class Visit(FrozenModel):
    """1 piece of the plan that runs on its own: 1 profile of 1 task, at 1 place. ``folder`` is the folder of its
    task inside the run's folder, and ``channels`` holds the image of each camera of each channel."""

    task: Name
    profile: Name
    folder: PurePosixPath = PurePosixPath()
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    result: VisitResult | None = None
    failures: list[Failure] = Field(default_factory=list)
    channels: dict[Name, dict[Name, Image]] = Field(min_length=1)

    def images(self) -> dict[str, Image]:
        """Each image of the visit, by camera."""
        return {camera: image for cameras in self.channels.values() for camera, image in cameras.items()}

    def with_images(self, images: dict[str, Image]) -> Self:
        """The visit with each image of ``images`` in place of its camera's."""
        channels = {
            name: {camera: images.get(camera, image) for camera, image in cameras.items()}
            for name, cameras in self.channels.items()
        }
        return self.model_copy(update={"channels": channels})

    @property
    def status(self) -> VisitStatus:
        """Its result once it ended; before that, running once it started, and pending until then."""
        if self.result is not None:
            return VisitStatus(self.result)
        return VisitStatus.RUNNING if self.started_at is not None else VisitStatus.PENDING

    @property
    def progress(self) -> tuple[int, int]:
        """Return the lowest collected count and the highest planned count across cameras.
        The two counts can come from different cameras. Dropped frames do not advance the collected count.
        """
        images = self.images().values()
        return min(image.frames_collected for image in images), max(image.frames_total for image in images)

    def image_status(self, camera: str) -> ImageStatus:
        """Report frame coverage. Collecting all planned frames yields ``completed``.
        Accounting for the rest with dropped ranges yields ``gaps``. Both can be known before the writer closes.
        """
        image = self.images()[camera]
        if image.frames_collected == image.frames_total:
            return ImageStatus.COMPLETED
        if image.frames_collected + image.frames_dropped == image.frames_total:
            return ImageStatus.GAPS
        if self.result is None:
            return ImageStatus.COLLECTING if image.locations else ImageStatus.PENDING
        if self.result == "skipped":
            return ImageStatus.SKIPPED
        return ImageStatus.PARTIAL if image.frames_collected else ImageStatus.FAILED

    def location_status(self, camera: str) -> LocationStatus:
        """Report ``available`` once a successful close is recorded, even for an image with missing frames.
        Until then the location is ``writing`` while the visit has no result and ``failed`` once it ends.
        """
        image = self.images()[camera]
        if image.closed_at is not None:
            return LocationStatus.AVAILABLE
        return LocationStatus.WRITING if self.result is None else LocationStatus.FAILED

    def missing(self) -> dict[str, int]:
        """Each camera that neither collected nor dropped all the frames planned, with how many it misses."""
        return {
            camera: missing
            for camera, image in self.images().items()
            if (missing := image.frames_total - image.frames_collected - image.frames_dropped) > 0
        }


class Acquisition(FrozenModel):
    """The record of 1 acquisition. ``name`` is the one that a person gave it, if any, and ``folder`` its own folder
    under the storage root, which holds the record in ``.voxel`` and the folders of its visits. ``instrument_config``
    and ``instrument_state`` are what ran, frozen at Start, with the metadata of each task in the plan. ``revision``
    grows by 1 with each change."""

    schema_name: Literal["voxel.acquisition/1"] = Field(default=SCHEMA, alias="schema")
    id: UUID
    revision: int = Field(default=1, ge=1)
    operator: Operator
    host: Name
    created_at: AwareDatetime
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    result: AcquisitionResult | None = None
    failures: list[Failure] = Field(default_factory=list)
    name: str | None = None
    storage: StorageSpec
    folder: PurePosixPath
    instrument_config: dict[str, JsonValue]
    instrument_state: dict[str, JsonValue]
    visits: list[Visit] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not isinstance(self.instrument_config.get("id"), str):
            raise ValueError("instrument_config must give the instrument's 'id'")
        for folder in (self.folder, *(visit.folder for visit in self.visits)):
            if folder.is_absolute() or ".." in folder.parts:
                raise ValueError(f"Folder {folder} must be relative and stay under the storage root")
        if not self.folder.parts:
            raise ValueError("An acquisition needs a folder of its own")
        if self.started_at is not None and self.started_at < self.created_at:
            raise ValueError("started_at must not come before created_at")
        if self.ended_at is not None and self.ended_at < (self.started_at or self.created_at):
            raise ValueError("ended_at must not come before the acquisition")
        return self

    @property
    def instrument(self) -> str:
        """The id of the instrument that ran it."""
        return str(self.instrument_config["id"])

    @property
    def status(self) -> AcquisitionStatus:
        """Its result once it ended; before that, running once it started, and preparing until then."""
        if self.result is not None:
            return AcquisitionStatus(self.result)
        return AcquisitionStatus.RUNNING if self.started_at is not None else AcquisitionStatus.PREPARING

    def changed(self, **changes: object) -> Self:
        """The next revision, with ``changes`` to its fields, checked as a whole."""
        return self.model_validate({**self.model_dump(), **changes, "revision": self.revision + 1})

    def ended(self, result: AcquisitionResult, at: dt.datetime, failures: Sequence[Failure] = ()) -> Self:
        """The next revision, ended with ``result`` at ``at``. A visit that never started is skipped; a visit still
        open ends cancelled with a cancelled acquisition, interrupted with an interrupted one, and failed otherwise."""
        still_open: VisitResult = (
            "cancelled" if result == "cancelled" else "interrupted" if result == "interrupted" else "failed"
        )
        visits = [
            visit.model_copy(update={"result": "skipped"})
            if visit.started_at is None
            else visit.model_copy(update={"result": still_open, "ended_at": at})
            if visit.result is None
            else visit
            for visit in self.visits
        ]
        return self.changed(result=result, ended_at=at, failures=[*self.failures, *failures], visits=visits)

    def summary(self) -> dict[str, JsonValue]:
        """What a list of acquisitions shows of it: the operator's name, its tasks in the order they run, and how many
        visits it has and how many completed."""
        return {
            "operator": self.operator.name,
            "tasks": list(dict.fromkeys(visit.task for visit in self.visits)),
            "visits": len(self.visits),
            "completed": sum(visit.result == "completed" for visit in self.visits),
        }

    @classmethod
    def from_readers(cls, data: dict[str, Any]) -> Self:
        """Load the facts from ``acquisition.json``. Supplied statuses and visit progress are discarded
        so subsequent reads derive them from frame counts, timestamps and results.
        """
        facts = {key: value for key, value in data.items() if key != "status"}
        facts["visits"] = [
            {
                **{key: value for key, value in visit.items() if key not in ("status", "progress")},
                "channels": {
                    name: {
                        camera: {
                            **{key: value for key, value in image.items() if key != "status"},
                            "locations": [
                                {key: value for key, value in where.items() if key != "status"}
                                for where in image.get("locations", [])
                            ],
                        }
                        for camera, image in cameras.items()
                    }
                    for name, cameras in visit["channels"].items()
                },
            }
            for visit in data["visits"]
        ]
        return cls.model_validate(facts)

    def for_readers(self) -> dict[str, Any]:
        """The form of ``acquisition.json``: the stored facts, with each status worked out and added."""
        data = self.model_dump(mode="json", by_alias=True)
        data["status"] = self.status.value
        for visit, out in zip(self.visits, data["visits"], strict=True):
            out["status"], out["progress"] = visit.status.value, list(visit.progress)
            for cameras in out["channels"].values():
                for camera, image in cameras.items():
                    image["status"] = visit.image_status(camera).value
                    for where in image["locations"]:
                        where["status"] = visit.location_status(camera).value
        return data


class AcquisitionIssueCode(IssueCode):
    """Why an acquisition or one of its visits failed. Each stays in the acquisition's record."""

    ACQUISITION_FRAMES_MISSING = (
        "acquisition.frames_missing",
        "A visit ended with planned frames that never arrived. Frames recorded as dropped do not count.",
    )
    ACQUISITION_VISIT_FAILED = (
        "acquisition.visit_failed",
        "An error ended the visit. A capture error keeps its own code.",
    )
    ACQUISITION_FAILED = "acquisition.failed", "An error ended the acquisition. A capture error keeps its own code."
    ACQUISITION_INTERRUPTED = (
        "acquisition.interrupted",
        "The station stopped while the acquisition ran, so it has no recorded end.",
    )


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

    async def image_opened(self, camera: str, location: ImageLocation) -> None:
        """Save where ``camera`` writes its image, as soon as it opens it, so no image on storage is missing from the
        record."""

        def change(visit: Visit) -> Mapping[str, object]:
            image = visit.images()[camera].model_copy(update={"locations": [location]})
            return {"channels": visit.with_images({camera: image}).channels}

        await self._run.change_visit(self._index, change)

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
    "AcquisitionResult",
    "AcquisitionStatus",
    "Image",
    "ImageFormat",
    "ImageStatus",
    "Name",
    "Operator",
    "OperatorId",
    "Recording",
    "Visit",
    "VisitRecording",
    "VisitResult",
    "VisitStatus",
]
