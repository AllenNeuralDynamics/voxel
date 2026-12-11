"""Acquisition records track frame collection and writer closure separately.

``acquisition.json`` includes the statuses and visit progress derived from those facts.
"""

import datetime as dt
from collections.abc import Sequence
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, JsonValue, model_validator
from vxlib.imaging.writer import FrameRange
from vxlib.issues import Failure
from vxlib.schema import FrozenModel
from vxlib.vector import Transform

from vxl.storage import ImageLocation, LocationStatus, StorageSpec

from .operations import Operator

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
                raise ValueError(f"folder {folder} must be relative and stay under the storage root")
        if not self.folder.parts:
            raise ValueError("an acquisition needs a folder of its own")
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
