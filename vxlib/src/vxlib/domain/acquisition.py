"""The portable acquisition record. Status and progress follow from the recorded visits and images."""

import datetime as dt
from collections.abc import Sequence
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, JsonValue, field_validator, model_validator

from vxlib.domain.metadata import MetadataSchemaChoice, Operator, SampleChoice
from vxlib.domain.storage import ImageLocation, LocationStatus, StorageSpec
from vxlib.imaging import FrameRange, Transform
from vxlib.issues import Failure, IssueCode, RecordsError
from vxlib.schema import FrozenModel, TopicModel

SCHEMA = "voxel.acquisition/1"
"""The name and major version of the public form. A change that breaks a reader gets a new major version."""


# Inline the key constraint so generated clients see string-indexed channel and camera dictionaries.
Name = Annotated[str, Field(min_length=1)]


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


class FrameCoverage(StrEnum):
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


class ImageFile(FrozenModel):
    """An image relative to one original acquisition folder. A shared store can have several writers."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    root: int = Field(ge=0, strict=True)
    path: Name
    writer: Name | None = None

    @model_validator(mode="after")
    def _relative(self) -> Self:
        if ":" in self.path or "\\" in self.path or any(p in {"", ".", ".."} for p in self.path.split("/")):
            raise ValueError("Image paths must stay inside the acquisition folder")
        return self

    @classmethod
    def register(cls, location: ImageLocation, folder: PurePosixPath, roots: list[ImageLocation]) -> Self:
        """Add a writer's folder once, preserving the filename it actually opened."""
        address = (location.path if location.kind == "local" else location.key).replace("\\", "/")
        prefix, marker, path = ("/" + address).rpartition(f"/{folder}/")
        if not marker:
            raise ValueError(f"Image outside acquisition folder: {address}")
        base = (prefix + marker)[1:-1]
        if location.kind == "local":
            root = location.model_copy(update={"path": base})
        else:
            root = location.model_copy(update={"key": base})
            for index, other in enumerate(roots):
                if other.kind == "object" and (other.store, other.bucket, other.key) == (root.store, root.bucket, base):
                    return cls(root=index, path=path, writer=location.host if other.host != location.host else None)
        if root not in roots:
            roots.append(root)
        return cls(root=roots.index(root), path=path)


class Image(FrozenModel):
    """One camera's image during a visit. Axis 0 of ``transform`` counts planned frames,
    and the transform locates pixel centers in specimen µm. ``frames_collected`` counts
    frames accepted into writer memory. ``dropped`` records inclusive frame ranges.
    ``closed_at`` records a successful writer close, including for a partial image.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    format: ImageFormat = ImageFormat.OME_ZARR
    transform: Transform
    file: ImageFile | None = None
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

    @property
    def frames_missing(self) -> int:
        return max(0, self.frames_total - self.frames_collected - self.frames_dropped)

    def coverage(self, result: VisitResult | None) -> FrameCoverage:
        """Frame coverage can be known before the writer closes."""
        if self.frames_collected == self.frames_total:
            return FrameCoverage.COMPLETED
        if self.frames_collected + self.frames_dropped == self.frames_total:
            return FrameCoverage.GAPS
        if result is None:
            return FrameCoverage.COLLECTING if self.file else FrameCoverage.PENDING
        if result == "skipped":
            return FrameCoverage.SKIPPED
        return FrameCoverage.PARTIAL if self.frames_collected else FrameCoverage.FAILED

    def storage_status(self, result: VisitResult | None) -> LocationStatus:
        """A partial image can still have a successfully closed file."""
        if self.closed_at is not None:
            return LocationStatus.AVAILABLE
        return LocationStatus.WRITING if result is None else LocationStatus.FAILED

    def report(self, result: VisitResult | None) -> "ImageReport":
        return ImageReport(coverage=self.coverage(result), storage=self.storage_status(result))


class ImageReport(FrozenModel):
    """Frame coverage and the outcome of writing the image."""

    coverage: FrameCoverage
    storage: LocationStatus


class VisitReport(TopicModel, frozen=True):
    """How 1 visit is doing, worked out from its facts: its status, its progress (:attr:`Visit.progress`), and its
    images by camera."""

    status: VisitStatus
    progress: tuple[int, int]
    images: dict[Name, ImageReport]


class Visit(TopicModel, frozen=True):
    """1 piece of the plan that runs on its own: 1 profile of 1 task, at 1 place. ``folder`` is the folder of its
    task inside the run's folder, and ``channels`` holds the image of each camera of each channel."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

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

    def image_status(self, camera: str) -> FrameCoverage:
        return self.images()[camera].coverage(self.result)

    def location_status(self, camera: str) -> LocationStatus:
        return self.images()[camera].storage_status(self.result)

    def missing(self) -> dict[str, int]:
        """Each camera that neither collected nor dropped all the frames planned, with how many it misses."""
        return {camera: missing for camera, image in self.images().items() if (missing := image.frames_missing) > 0}

    def report(self) -> VisitReport:
        """How this visit is doing."""
        return VisitReport(
            status=self.status,
            progress=self.progress,
            images={camera: image.report(self.result) for camera, image in self.images().items()},
        )


type TaskStatus = AcquisitionResult | Literal["pending", "running", "skipped"]


class AcquisitionTask(FrozenModel):
    """A frozen plan entry and its execution, derived without copying the visits."""

    id: str
    sample: SampleChoice | None
    metadata: dict[str, JsonValue]
    visits: tuple[int, ...]
    started_at: AwareDatetime | None
    ended_at: AwareDatetime | None
    status: TaskStatus


class AcquisitionReport(TopicModel, frozen=True):
    """How 1 acquisition and each of its visits are doing, worked out from its facts, for a reader that cannot work
    them out itself. ``visits`` are in the order of the acquisition's visits."""

    status: AcquisitionStatus
    visits: list[VisitReport]


class Acquisition(TopicModel, frozen=True):
    """The portable facts in ``.voxel/acquisition.json`` and the Station database.

    The instrument configuration and state are frozen at Start. The plan holds each task's sample and metadata.
    Each root is one original acquisition folder. ``record_root`` identifies the folder with ``.voxel`` when known.
    Images use paths relative to their root so the folders can be consolidated without rewriting the record.
    """

    model_config = ConfigDict(serialize_by_alias=True, json_schema_serialization_defaults_required=True)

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
    interruption_detected_at: AwareDatetime | None = None
    roots: list[ImageLocation] = Field(default_factory=list)
    record_root: int | None = Field(default=None, ge=0, strict=True)
    folder: PurePosixPath
    instrument_config: dict[str, JsonValue]
    instrument_state: dict[str, JsonValue]
    visits: list[Visit] = Field(min_length=1)

    @field_validator("instrument_state")
    @classmethod
    def _check_state(cls, state: dict[str, JsonValue]) -> dict[str, JsonValue]:
        if "metadata_schema" not in state:
            raise ValueError("instrument_state must include the frozen metadata_schema")
        MetadataSchemaChoice.model_validate(state["metadata_schema"])
        return state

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

    @model_validator(mode="after")
    def _references(self) -> Self:
        if self.record_root is not None and self.record_root >= len(self.roots):
            raise ValueError("Unknown record root")
        paths: set[str] = set()
        for visit in self.visits:
            for cameras in visit.channels.values():
                for image in cameras.values():
                    if file := image.file:
                        if file.root >= len(self.roots) or file.path in paths:
                            raise ValueError(f"Unknown root or duplicate image path: {file.path}")
                        paths.add(file.path)
        return self

    def image_location(self, image: Image) -> ImageLocation | None:
        """Resolve the original address. In a consolidated copy, use the relative file path directly."""
        if not (file := image.file):
            return None
        root = self.roots[file.root]
        if root.kind == "local":
            return root.model_copy(update={"path": f"{root.path}/{file.path}"})
        return root.model_copy(update={"key": f"{root.key}/{file.path}", "host": file.writer or root.host})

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

    @property
    def storage(self) -> StorageSpec:
        """The request frozen in the instrument state at Start."""
        return StorageSpec.model_validate(self.instrument_state.get("storage", {}))

    @property
    def metadata_schema(self) -> MetadataSchemaChoice:
        """The imaging schema frozen at Start, independent of the Hub's current types."""
        return MetadataSchemaChoice.model_validate(self.instrument_state["metadata_schema"])

    def _plan(self) -> dict[str, dict[str, JsonValue]]:
        plan = self.instrument_state.get("plan")
        if not isinstance(plan, list):
            return {}
        return {key: item for item in plan if isinstance(item, dict) and isinstance(key := item.get("id"), str)}

    def tasks(self) -> list[AcquisitionTask]:
        """Tasks in first-visit order, followed by plan entries with no visits."""
        plan = self._plan()
        groups: dict[str, list[int]] = {}
        for index, visit in enumerate(self.visits):
            groups.setdefault(visit.task, []).append(index)
        for task_id in plan:
            groups.setdefault(task_id, [])
        return [self._task(task_id, plan.get(task_id, {}), indices) for task_id, indices in groups.items()]

    def _task(self, task_id: str, plan: dict[str, JsonValue], indices: list[int]) -> AcquisitionTask:
        visits = [self.visits[i] for i in indices]
        start = min((v.started_at for v in visits if v.started_at is not None), default=None)
        end = max((v.ended_at for v in visits if v.ended_at is not None and v.result != "skipped"), default=None)
        results = {v.result for v in visits}
        status: TaskStatus
        if start is None:
            status, end = ("pending" if self.result is None else "skipped"), None
        elif results == {"completed"}:
            status = "completed"
        elif "failed" in results:
            status = "failed"
        elif "interrupted" in results:
            status, end = "interrupted", None
        elif "cancelled" in results:
            status = "cancelled"
        elif self.result is None:
            status, end = "running", None
        else:
            # A stop between visits ends an incomplete task, even if its last visit completed.
            status = self.result if self.result in ("cancelled", "interrupted") else "failed"
            end = self.ended_at
        return AcquisitionTask.model_validate(
            {
                "id": task_id,
                "sample": plan.get("sample"),
                "metadata": plan.get("metadata", {}),
                "visits": indices,
                "started_at": start,
                "ended_at": end,
                "status": status,
            }
        )

    def changed(self, **changes: object) -> Self:
        """The next revision, with ``changes`` to its fields, checked as a whole."""
        if self.result is not None:
            raise ValueError("A finalized acquisition cannot be revised.")
        return self.model_validate({**dict(self), **changes, "revision": self.revision + 1})

    def ended(self, result: AcquisitionResult, at: dt.datetime, failures: Sequence[Failure] = ()) -> Self:
        """The next revision, ended with ``result`` at ``at``. A visit that never started is skipped; a visit still
        open ends cancelled with a cancelled acquisition, interrupted with an interrupted one, and failed otherwise."""
        if result == "completed" and any(visit.result != "completed" for visit in self.visits):
            result = "failed"
            failures = [
                *failures,
                Failure(code=AcquisitionIssueCode.ACQUISITION_FAILED, msg="The recorder ended with unfinished visits."),
            ]
        end = None if result == "interrupted" else at
        still_open: VisitResult = (
            "cancelled" if result == "cancelled" else "interrupted" if result == "interrupted" else "failed"
        )
        visits = [
            visit.model_copy(update={"result": "skipped"})
            if visit.started_at is None
            else visit.model_copy(update={"result": still_open, "ended_at": end})
            if visit.result is None
            else visit
            for visit in self.visits
        ]
        return self.changed(
            result=result,
            ended_at=end,
            interruption_detected_at=at if result == "interrupted" else None,
            failures=[*self.failures, *failures],
            visits=visits,
        )

    def summary(self) -> dict[str, JsonValue]:
        """What a list of acquisitions shows of it: its name and folder, its operator, when it started and ended, its
        tasks in the order they run, and how many visits it has and how many completed."""
        tasks = self.tasks()
        samples: dict[str, SampleChoice] = {}
        for task in tasks:
            if task.sample and task.started_at is not None:
                samples.setdefault(task.sample.id, task.sample)
        return {
            "samples": [sample.model_dump(mode="json") for sample in samples.values()],
            **self.model_dump(mode="json", include={"name", "folder", "started_at", "ended_at"}),
            "operator": self.operator.name,
            "operator_id": self.operator.id,
            "tasks": [task.id for task in tasks if task.visits],
            "visits": len(self.visits),
            "completed": sum(visit.result == "completed" for visit in self.visits),
        }

    def report(self) -> AcquisitionReport:
        """How this acquisition and each of its visits are doing."""
        return AcquisitionReport(status=self.status, visits=[visit.report() for visit in self.visits])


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


class AcquisitionNotFoundError(RecordsError, LookupError):
    """No acquisition has the given id."""
