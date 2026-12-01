import asyncio
import datetime
import getpass
import logging
import math
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from rigup.device import DeviceHandle, DeviceInterface, NotObservedError, PropResults, Result
from rigup.device.handle import PropModels
from vxl_records import (
    AcquisitionManifest,
    AcquisitionOrigin,
    AcquisitionVolume,
    DatasetLocation,
    DatasetStatus,
    LocationStatus,
    PlannedVolume,
    StorageSpec,
    VoxelRecords,
)
from vxlib.history import Change, HistoryState, UndoHistory
from vxlib.lifecycle import Teardown  # noqa: TC002 — runtime annotation alias
from vxlib.reactivity import Cell, Computed, Derived, Emitter, ReactiveQuery, Readable, Subscribable
from vxlib.schema import FrozenModel
from vxlib.vector import Transform, Vec3D

from vxl._legacy.devices.axes.continuous import ContinuousAxisHandle, StepMode, TTLStepperConfig
from vxl._legacy.devices.daq.clocked import Signals
from vxl._legacy.hal import HAL, HardwareTopology
from vxl.devices.camera import AreaCameraHandle, AreaROI, CaptureState
from vxl.live import LiveLayer, LiveSourceEmission, LiveViewport, live_source_header
from vxl.live.protocol import StagePosition
from vxl.metadata import ExperimentMetadata, resolve_metadata_class
from vxl.storage import StorageSpec as NewStorageSpec
from vxl.system import Remote, System, remote_store_fingerprint

from .config import (
    AcquisitionTask,
    Bounds,
    ChannelConfig,
    ChannelPatch,
    InstrumentConfig,
    InstrumentDefaults,
    InstrumentPreset,
    InstrumentState,
    IterationOrder,
    Point2D,
    ProfileConfig,
    ProfilePatch,
    RoutingRule,
    TaskPatch,
    WriterPatch,
)
from .errors import (
    InstrumentBusyError,
    OperationRejectedError,
    SettingsPersistenceError,
    StartupError,
    Violation,
    ViolationLoc,
)
from .planning import resolve_xy, resolve_z
from .store import PROMOTABLE_FIELDS, InstrumentStore

logger = logging.getLogger(__name__)

_LEGACY_LOCATION = TypeAdapter(DatasetLocation)


async def _stack_transform(camera: AreaCameraHandle, frames: int, z_step: float, magnification: float) -> Transform:
    """A Z stack as the camera writes it: ``frames`` frames ``z_step`` µm apart, each of the camera's current
    frame, with pixels of its binned pixel size behind ``magnification``."""
    roi, sensor = await camera.roi.get(), await camera.sensor.get()
    binning = int(await camera.props.get_value("binning"))
    px, py = sensor.pixel_um.x * binning / magnification, sensor.pixel_um.y * binning / magnification
    zero = Vec3D(z=0.0, y=0.0, x=0.0)
    steps = (Vec3D(z=z_step, y=0.0, x=0.0), Vec3D(z=0.0, y=py, x=0.0), Vec3D(z=0.0, y=0.0, x=px))
    return Transform(zero, steps, (frames, roi.h // binning, roi.w // binning))


def _new_storage(spec: StorageSpec) -> NewStorageSpec:
    """The legacy storage request as the new type that the cameras and the system take. Its path is not in the new
    type: it goes first in each subpath."""
    return NewStorageSpec.model_validate({"remote": spec.model_dump().get("remote")})


async def _gather_hardware[T](*calls: Awaitable[T]) -> list[T]:
    """Finish every hardware call before reporting failures, so cleanup cannot race preparation."""
    results = await asyncio.gather(*calls, return_exceptions=True)
    if errors := [result for result in results if isinstance(result, BaseException)]:
        raise BaseExceptionGroup("Hardware operations failed", errors)
    return [result for result in results if not isinstance(result, BaseException)]


class AcquisitionRequest(BaseModel):
    """Parameters of an acquisition run. Shared by the instrument API and web request body."""

    storage: StorageSpec
    task_ids: list[str] | None = None
    operator: str | None = None


class AcquisitionPhase(StrEnum):
    """The current operational phase of an active acquisition."""

    POSITIONING = "positioning"
    CONFIGURING = "configuring"
    CAPTURING = "capturing"
    FINALIZING = "finalizing"
    STOPPING = "stopping"


class ActiveAcquisition(FrozenModel):
    """Transient execution progress linked to a durable acquisition manifest."""

    id: uuid.UUID
    manifest_revision: int = Field(ge=1)
    volume_index: int = Field(ge=0)
    phase: AcquisitionPhase
    frames_captured: int = Field(default=0, ge=0)


class IdleActivity(FrozenModel):
    """No preview or capture is running."""

    kind: Literal["idle"] = "idle"


class PreviewActivity(FrozenModel):
    """Preview streams the listed channels."""

    kind: Literal["preview"] = "preview"
    channels: tuple[str, ...] = Field(min_length=1)


class CaptureActivity(FrozenModel):
    """A capture owns the hardware and streams the channels of the volume it is capturing."""

    kind: Literal["capture"] = "capture"
    channels: tuple[str, ...] = ()  # empty until the first volume is configured
    acquisition: ActiveAcquisition | None = None  # None until the durable manifest exists


# What the instrument is doing: the single source for preview and capture state.
Activity = Annotated[IdleActivity | PreviewActivity | CaptureActivity, Field(discriminator="kind")]


@dataclass(frozen=True)
class Channel:
    """Runtime handles for one protocol channel.

    The channel config remains canonical in :class:`InstrumentState`; this object only holds the
    stable hardware handles resolved from that config.
    """

    id: str
    camera: AreaCameraHandle
    laser: DeviceHandle

    async def prepare_laser(self) -> None:
        """Establish digital modulation and accommodate source startup with output inhibited."""
        await self.disable_laser_output()
        await self.laser.call("set_modulation_mode", "digital")
        await self.laser.call("source_enable", wait=True)

    async def enable_laser_output(self) -> None:
        """Permit output, waiting for deferred startup in source-only implementations."""
        await self.laser.call("output_enable", wait=True)

    async def disable_laser_output(self) -> None:
        """Inhibit output while retaining source permission."""
        await self.laser.call("output_disable")


class Instrument:
    """An opened instrument: hardware, persisted acquisition state, and active-profile orchestration."""

    def __init__(self, store: InstrumentStore, *, records: VoxelRecords, system: System | None = None) -> None:
        """Construct an instrument from its store without opening hardware."""
        self._hal = HAL(store.config.hal, name=store.home.name)
        self._store = store
        self._records = records
        self._system = system if system is not None else System()
        self._remote_stores: dict[str, Remote] = {}
        self._active_profile_id = Cell[str](next(iter(self._store.value.imaging.profiles)))
        # Channels the user turned off for preview; reset whenever the active profile changes.
        self._preview_excluded = Cell[frozenset[str]](frozenset())
        self._preview_channels = Computed[tuple[str, ...]](
            self._store,
            self._active_profile_id,
            self._preview_excluded,
            fn=self._compute_preview_channels,
        )
        self._channels: dict[str, Channel] = {}
        self._preview_unsubs: list[Teardown] = []
        self._device_unsubs: list[Teardown] = []
        self._device_props_updates = Emitter[tuple[str, PropModels]]()
        self._preview = Emitter[LiveSourceEmission]()
        self._stream_revision = Cell(0)
        self._preview_source_ids: dict[str, str] = {}
        self._preview_positions: dict[str, dict[int, StagePosition | None]] = {}
        self._viewport = LiveViewport()
        self._activity = Cell[Activity](IdleActivity())
        self._busy = Derived(self._activity, fn=lambda activity: isinstance(activity, CaptureActivity))
        self._lock = asyncio.Lock()  # Serializes the hardware-driving state machine(s)
        self._history = UndoHistory()
        self._acq_task: asyncio.Task[None] | None = None  # the in-flight acquisition run, if any
        self.fov: ReactiveQuery[tuple[float, float]] = ReactiveQuery(fn=self._compute_current_fov)
        self.profile_fovs = Computed[dict[str, dict[str, Bounds]]](
            self._store,
            self._device_props_updates,
            fn=self._compute_profile_fovs,
        )
        self.planned_volumes = Computed[list[PlannedVolume]](
            self._store,
            self.profile_fovs,
            fn=self._compute_volumes,
        )

    @classmethod
    def from_path(cls, home: Path | str, *, records: VoxelRecords, system: System | None = None) -> Self:
        """Load an instrument from disk without opening hardware."""
        return cls(InstrumentStore.load(home), records=records, system=system)

    @property
    def path(self) -> Path:
        """The instrument's on-disk home (``<name>.voxel/``)."""
        return self._store.home

    @property
    def config_path(self) -> Path:
        """The instrument's config file path (``<name>.voxel/config.yaml``)."""
        return self._store.home / "config.yaml"

    @property
    def config(self) -> InstrumentConfig:
        """The current persisted hardware definition and defaults."""
        return self._store.config

    @property
    def hardware_config(self) -> HardwareTopology:
        """Hardware topology without runtime device handles."""
        return self._hal.topology

    @property
    def state(self) -> Readable[InstrumentState]:
        """Committed acquisition state as a read-only reactive view."""
        return self._store

    @property
    def default(self) -> Readable[InstrumentDefaults]:
        """Persisted defaults, updated by ``save_as_default``."""
        return self._store.default

    @property
    def active_profile_id(self) -> Readable[str]:
        """The selected profile's ID."""
        return self._active_profile_id

    @property
    def active_profile(self) -> ProfileConfig:
        """The selected profile's configuration."""
        return self._store.value.imaging.profiles[self._active_profile_id.value]

    @property
    def active_channels(self) -> Mapping[str, Channel]:
        """Runtime channels used by the active profile."""
        return {ch_id: self._channels[ch_id] for ch_id in self.active_profile.channels if ch_id in self._channels}

    @property
    def activity(self) -> Readable[Activity]:
        """What the instrument is doing: idle, previewing, or capturing, with that activity's details."""
        return self._activity

    @property
    def busy(self) -> Readable[bool]:
        """Whether a capture owns the hardware, so manual changes are rejected."""
        return self._busy

    @property
    def preview_channels(self) -> Readable[tuple[str, ...]]:
        """Active-profile channels that preview runs, in profile order."""
        return self._preview_channels

    @property
    def history(self) -> Readable[HistoryState]:
        """Next undo/redo labels for this instrument session."""
        return self._history.state

    @property
    def preview(self) -> Subscribable[LiveSourceEmission]:
        """Mapped preview frames emitted by the instrument."""
        return self._preview

    @property
    def stream_revision(self) -> Readable[int]:
        """Session-local revision of the camera streams; it changes whenever earlier frames become stale."""
        return self._stream_revision

    @property
    def device_props(self) -> dict[str, PropModels]:
        """Latest successful property observations for every open device."""
        return {device_id: handle.props.cache for device_id, handle in self._hal.devices.items()}

    @property
    def device_interfaces(self) -> Mapping[str, DeviceInterface]:
        """Device interfaces discovered during startup."""
        return self._hal.device_interfaces

    @property
    def device_props_updates(self) -> Subscribable[tuple[str, PropModels]]:
        """Complete device property snapshots paired with their device IDs."""
        return self._device_props_updates

    @property
    def remote_stores(self) -> Mapping[str, Remote]:
        """Object stores configured identically on this process and every open camera host."""
        return dict(self._remote_stores)

    async def open(self) -> None:
        """Open hardware, validate compatibility, and apply the selected profile."""
        try:
            async with self._lock:
                await self._hal.open()
                self._device_unsubs = [
                    handle.props.subscribe(
                        lambda props, device_id=device_id: self._device_props_updates.emit((device_id, props))
                    )
                    for device_id, handle in self._hal.devices.items()
                ]
                await self._refresh_device_props()
                self._validate_startup()
                self._channels = self._build_channels()
                await self._inhibit_laser_outputs()
                await self._discover_remote_stores()
                for camera in self._hal.cameras.values():
                    self.fov.add_triggers(camera.frame_area_um)
                await self._apply_profile(self._active_profile_id.value)
                # Start warming imaging sources without waiting or permitting output.
                await _gather_hardware(
                    *(
                        self._hal.lasers[dev_id].call("source_enable", wait=False)
                        for dev_id in self._imaging_laser_ids()
                    )
                )
                for cam_id, camera in self._hal.cameras.items():
                    await self._subscribe_camera(cam_id, camera)
                await self.profile_fovs.refresh()
                await self.planned_volumes.refresh()
        except BaseException:
            try:
                await self.close()
            except Exception:
                logger.exception("Failed to clean up instrument after startup error")
            raise

    async def close(self) -> None:
        """Stop preview, close hardware, and clear history while retaining the selected profile."""
        self._preview_source_ids.clear()
        self._preview_positions.clear()
        for unsub in self._device_unsubs:
            unsub()
        self._device_unsubs = []
        results = list(await asyncio.gather(self.stop_preview(), return_exceptions=True))
        results.extend(
            await asyncio.gather(
                *(laser.call("source_disable") for laser in self._hal.lasers.values()), return_exceptions=True
            )
        )
        for unsub in self._preview_unsubs:
            unsub()
        self._preview_unsubs = []
        self.fov.clear_triggers()
        await self._hal.close()
        self._channels = {}
        self._remote_stores = {}
        async with self._lock:
            await self._history.clear()
        if errors := [result for result in results if isinstance(result, BaseException)]:
            raise BaseExceptionGroup("Instrument shutdown failed", errors)

    async def start_preview(self) -> None:
        """Start preview for the preview channels."""
        async with self._lock:
            await self._start_preview()

    async def stop_preview(self) -> None:
        """Stop preview if it is running."""
        async with self._lock:
            await self._stop_preview()

    async def set_preview_channels(self, channel_ids: Collection[str]) -> None:
        """Choose which active-profile channels preview runs, restarting a running preview with them.

        A running preview stops when no channel remains.
        """
        async with self._lock:
            self._ensure_not_busy("change the preview channels")
            channels = self.active_profile.channels
            if unknown := sorted(set(channel_ids) - set(channels)):
                raise OperationRejectedError(f"Not in the active profile: {', '.join(unknown)}")
            excluded = frozenset(dev_id for dev_id in channels if dev_id not in channel_ids)
            if excluded == self._preview_excluded.value:
                return
            previewing = isinstance(self._activity.value, PreviewActivity)
            if previewing:
                await self._stop_preview()
            await self._preview_excluded.set(excluded)
            if previewing and self._preview_channels.value:
                await self._start_preview()

    def update_viewport(self, viewport: LiveViewport | None = None) -> None:
        """Update the active cameras' viewport, or reapply it when omitted."""
        self._viewport = viewport if viewport is not None else self._viewport
        self._apply_viewport(self.active_channels)

    async def get_device_properties(self, device_id: str, names: Collection[str] | None = None) -> PropResults:
        """Read named device properties, or every introspected property when ``names`` is omitted."""
        handle = self._device(device_id)
        if names is None:
            return await handle.props.refresh()
        return await handle.props.get(*names)

    async def set_device_properties(self, device_id: str, properties: Mapping[str, Any]) -> PropResults:
        """Apply user edits and autosave selected accepted values in the active profile."""
        async with self._lock:
            self._ensure_not_busy("set device properties")
            results = await self._device(device_id).props.set(**properties)
            await self._autosave_properties(device_id, results)
            return results

    async def execute_device_command(
        self,
        device_id: str,
        command: str,
        args: Sequence[Any] = (),
        kwargs: Mapping[str, Any] | None = None,
    ) -> Result[Any]:
        """Execute a user command; persist applied ROIs for active-profile cameras."""
        async with self._lock:
            self._ensure_not_busy("execute a device command")
            result = await self._device(device_id).execute(command, *args, **dict(kwargs or {}))
            if (
                result.is_ok
                and command in {"update_roi", "reset_roi"}
                and device_id in self._hal.cameras
                and self._channel_for_camera(device_id) is not None
            ):
                roi = AreaROI.model_validate(result.unwrap())
                profile = self.active_profile
                await self._persist_device_edit(
                    device_id,
                    profile.model_copy(update={"rois": {**profile.rois, device_id: roi}}),
                )
            return result

    async def move_stage(
        self,
        *,
        x: float | None = None,
        y: float | None = None,
        z: float | None = None,
        wait: bool = False,
    ) -> None:
        """Move the supplied stage axes in micrometers, optionally waiting for completion."""
        async with self._lock:
            self._ensure_not_busy("move the stage")
            stage = self._hal.stage
            moves = [
                axis.move_to(position, wait=wait)
                for axis, position in ((stage.x, x), (stage.y, y), (stage.z, z))
                if position is not None
            ]
            await asyncio.gather(*moves)

    async def set_routing_rule(
        self,
        dimension: str,
        rule: RoutingRule,
        *,
        edit_id: uuid.UUID | None = None,
    ) -> Change[RoutingRule | None]:
        """Persist a rule without moving hardware; edit_id groups consecutive replacements of this dimension."""
        return await self._undoable_edit(
            "Set routing rule",
            lambda: rule,
            partial(self._write_routing_rule, dimension),
            edit_id=edit_id,
        )

    async def select_route(self, dimension: str, route: str) -> None:
        """Select a route without changing the persisted rule."""
        async with self._lock:
            self._ensure_not_busy("select route")
            self._routing_scope(dimension)
            if route not in self._hal.topology.optical_routing.root[dimension].routes:
                raise OperationRejectedError(f"No optical route '{dimension}.{route}'")
            await self._ensure_routes({dimension: route})

    async def apply_routing_rule(self, dimension: str | None = None) -> None:
        """Read the current XY position and apply one dimension's rule, or all rules, once."""
        async with self._lock:
            self._ensure_not_busy("apply routing rule")
            dimensions = self._routing_scope(dimension)
            if not dimensions:
                return
            stage = self._hal.stage
            x, y = await asyncio.gather(stage.x.position.get(), stage.y.position.get())
            routes = self._store.value.resolve_routes(self._hal.topology, x=x, y=y)
            if missing := [dev_id for dev_id in dimensions if dev_id not in routes]:
                raise OperationRejectedError(f"No routing rule for: {', '.join(missing)}")
            await self._ensure_routes({dev_id: routes[dev_id] for dev_id in dimensions})

    async def set_active_profile(self, profile_id: str) -> str:
        """Apply a saved profile to hardware, restarting preview if it was running."""
        async with self._lock:
            self._ensure_not_busy("select the active profile")
            if profile_id == self._active_profile_id.value:
                return profile_id  # already active — avoid preview flicker and hardware churn
            async with self._pause_preview_for_reconfiguration():
                await self._apply_profile(profile_id)
            return profile_id

    async def apply_settings(self) -> None:
        """Apply the active profile's saved device properties and camera ROIs to hardware."""
        async with self._lock:
            self._ensure_not_busy("apply device settings")
            async with self._pause_preview_for_reconfiguration():
                await self._apply_settings()

    async def update_signals(self, generator_id: str, signals: Signals) -> None:
        """Apply a signal-generator configuration and save it in the active profile."""
        async with self._lock:
            self._ensure_idle("update synchronized outputs")
            handle = self._hal.signal_generators.get(generator_id)
            if handle is None:
                raise OperationRejectedError(f"Signal generator '{generator_id}' not provisioned")
            await handle.load(signals)
            await self._update_active_profile_config(
                self.active_profile.model_copy(update={"sync": {**self.active_profile.sync, generator_id: signals}})
            )

    async def update_profile(self, patch: ProfilePatch) -> Change[tuple[str, ProfilePatch]]:
        """Persist active-profile fields and return their change with the profile ID."""
        return await self._undoable_edit(
            "Update the active profile",
            lambda: (self._active_profile_id.value, patch),
            self._write_profile,
        )

    async def update_channel(self, channel_id: str, patch: ChannelPatch) -> Change[ChannelPatch]:
        """Persist channel fields and return their committed change."""
        return await self._undoable_edit(
            "Update a channel",
            lambda: patch,
            partial(self._write_channel, channel_id),
        )

    async def update_output(self, patch: WriterPatch) -> Change[WriterPatch]:
        """Persist output settings and return their committed change."""
        return await self._undoable_edit("Update output settings", lambda: patch, self._write_output)

    async def update_metadata(self, **fields: Any) -> Change[dict[str, Any]]:
        """Merge metadata fields and return the schema-validated change."""
        return await self._undoable_edit(
            "Update metadata",
            lambda: {**self._store.value.metadata, **fields},
            self._write_metadata,
        )

    async def set_metadata_schema(self, schema: type[ExperimentMetadata] | str) -> None:
        """Change the metadata schema and clear history.

        Retain compatible field values; use schema defaults if validation fails.
        """
        async with self._lock:
            self._ensure_not_busy("change the metadata schema")
            cls = resolve_metadata_class(schema) if isinstance(schema, str) else schema
            carried = {k: v for k, v in self._store.value.metadata.items() if k in cls.model_fields}
            try:
                metadata = cls.model_validate(carried).model_dump()
            except ValidationError:
                metadata = cls().model_dump()
            await self._store.update(metadata_cls=cls, metadata=metadata)
            await self._history.clear()

    async def save_as_default(self, include: Collection[str] = PROMOTABLE_FIELDS) -> None:
        """Save selected baseline fields as instrument defaults.

        ``include`` defaults to all ``PROMOTABLE_FIELDS``; other defaults remain unchanged.
        """
        async with self._lock:
            self._ensure_not_busy("save instrument defaults")
            await self._store.save_as_default(include)

    async def restore_default(self, include: Collection[str] = PROMOTABLE_FIELDS) -> None:
        """Restore selected instrument defaults and clear history.

        ``include`` defaults to all ``PROMOTABLE_FIELDS``; the plan, metadata, and excluded fields remain unchanged.
        """
        async with self._lock:
            self._ensure_not_busy("restore instrument defaults")
            await self._store.restore_default(include)
            await self._history.clear()

    async def apply_preset(self, preset: InstrumentPreset) -> None:
        """Replace reusable state from a preset while idle and clear history.

        Retain specimen metadata when its schema is unchanged; otherwise use the new schema's defaults.
        """
        async with self._lock:
            self._ensure_idle("apply an instrument preset")
            active_profile_id = self._active_profile_id.value
            next_profile_id = (
                active_profile_id
                if active_profile_id in preset.imaging.profiles
                else next(iter(preset.imaging.profiles))
            )
            await self._store.apply_preset(preset)
            await self._history.clear()
            await self._active_profile_id.set(next_profile_id)
            await self._preview_excluded.set(frozenset())

    async def add_task(self, task: AcquisitionTask) -> Change[list[AcquisitionTask]]:
        """Append a task and return the resulting plan change."""

        def prepare() -> list[AcquisitionTask]:
            plan = self._store.value.plan
            if any(existing.id == task.id for existing in plan):
                raise OperationRejectedError(f"Task '{task.id}' already exists")
            return [*plan, task]

        return await self._undoable_edit("Add task", prepare, self._write_plan)

    async def update_task(
        self,
        task_id: str,
        patch: TaskPatch,
        *,
        edit_id: uuid.UUID | None = None,
    ) -> Change[AcquisitionTask]:
        """Patch one task without changing its plan position."""

        def prepare() -> AcquisitionTask:
            for existing in self._store.value.plan:
                if existing.id == task_id:
                    return AcquisitionTask.model_validate({**existing.model_dump(), **patch.changes()})
            raise OperationRejectedError(f"No such task '{task_id}'")

        return await self._undoable_edit("Update task", prepare, self._write_task, edit_id=edit_id)

    async def remove_tasks(self, task_ids: Sequence[str]) -> Change[list[AcquisitionTask]]:
        """Remove tasks as one undoable plan edit."""

        def prepare() -> list[AcquisitionTask]:
            plan = self._store.value.plan
            known = {task.id for task in plan}
            if unknown := [task_id for task_id in task_ids if task_id not in known]:
                raise OperationRejectedError("; ".join(f"No such task '{tid}'" for tid in unknown))
            removed = set(task_ids)
            return [task for task in plan if task.id not in removed]

        return await self._undoable_edit("Remove tasks", prepare, self._write_plan)

    async def reorder_tasks(self, task_ids: Sequence[str]) -> Change[list[AcquisitionTask]]:
        """Replace the task order as one undoable plan edit."""

        def prepare() -> list[AcquisitionTask]:
            plan = self._store.value.plan
            current = {task.id: task for task in plan}
            if len(task_ids) != len(set(task_ids)) or set(task_ids) != set(current):
                raise OperationRejectedError("Task order must contain every task ID exactly once")
            return [current[task_id] for task_id in task_ids]

        return await self._undoable_edit("Reorder tasks", prepare, self._write_plan)

    async def undo(self) -> None:
        """Undo the last recorded edit without driving hardware."""
        async with self._lock:
            self._ensure_not_busy("undo")
            await self._history.undo()

    async def redo(self) -> None:
        """Replay the next recorded edit without driving hardware."""
        async with self._lock:
            self._ensure_not_busy("redo")
            await self._history.redo()

    async def start_acquisition(self, request: AcquisitionRequest) -> AcquisitionManifest:
        """Start a background acquisition and return its durable manifest.

        Capture the requested tasks, or all tasks if omitted, in traversal order. Validate camera storage
        access before creating the acquisition record; progress is published through ``activity``.
        """
        storage = request.storage
        # Snapshot state and enter the capture activity in one locked transition, so an edit cannot commit
        # between planning and freezing the run state. The lock is released before preflight and capture; the
        # busy capture then rejects every other state transition.
        async with self._lock:
            if self._busy.value:
                raise InstrumentBusyError("An acquisition is already in progress")
            state = self._store.value
            known = {task.id for task in state.plan}
            selected = None if request.task_ids is None else set(request.task_ids)
            if selected is not None and (unknown := selected - known):
                raise OperationRejectedError("; ".join(f"No such task '{task_id}'" for task_id in sorted(unknown)))
            volumes = [
                AcquisitionVolume.model_validate(volume.model_dump())
                for volume in self.planned_volumes.value
                if selected is None or volume.task in selected
            ]
            if not volumes:
                raise OperationRejectedError("No tasks planned — add tasks before acquiring")
            await self._stop_preview()
            await self._activity.set(CaptureActivity())
        try:
            # Preflight: every camera in the plan must be able to write `storage`, tested on its own node
            # (round-trip write). Any failure raises here — before a manifest, motion, or capture.
            detections = {
                state.imaging.channels[ch_id].detection
                for v in volumes
                for ch_id in state.imaging.profiles[v.profile].channels
                if ch_id in state.imaging.channels
            }
            cameras = [self._hal.cameras[d] for d in detections if d in self._hal.cameras]
            await asyncio.gather(*(cam.check_writable(_new_storage(storage)) for cam in cameras))

            manifest = AcquisitionManifest(
                id=uuid.uuid4(),
                instrument=self.path.stem,
                origin=AcquisitionOrigin(
                    host=self._system.hostname(),
                    operator=request.operator or getpass.getuser(),
                ),
                created_at=datetime.datetime.now(tz=datetime.UTC),
                storage=storage,
                state_snapshot=state.model_dump(mode="json"),
                hardware_snapshot=self._hal.topology.model_dump(mode="json"),
                volumes=volumes,
            )
            await self._records.acquisitions.create(manifest)
            try:
                await self._records.logs.open_acquisition_window(manifest.id)
            except Exception:
                logger.exception("Failed to open the log window for acquisition %s", manifest.id)
            manifest = await self._records.acquisitions.start_acquisition(manifest.id)
        except BaseException:
            await self._activity.set(IdleActivity())
            raise

        acquisition = ActiveAcquisition(
            id=manifest.id,
            manifest_revision=manifest.revision,
            volume_index=0,
            phase=AcquisitionPhase.CONFIGURING,
        )
        await self._activity.set(CaptureActivity(acquisition=acquisition))
        self._acq_task = asyncio.create_task(self._execute_acquisition(manifest))
        return manifest

    async def stop_acquisition(self) -> None:
        """Cancel the active acquisition and await its cleanup."""
        if (task := self._acq_task) is not None and not task.done():
            activity = self._activity.value
            if isinstance(activity, CaptureActivity) and (acquisition := activity.acquisition) is not None:
                stopping = acquisition.model_copy(update={"phase": AcquisitionPhase.STOPPING})
                await self._activity.set(activity.model_copy(update={"acquisition": stopping}))
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def wait_acquisition(self) -> None:
        """Wait for acquisition completion, or return immediately if none has started."""
        if (task := self._acq_task) is not None:
            with suppress(asyncio.CancelledError):
                await task

    async def _discover_remote_stores(self) -> None:
        """Materialize the conservative object-store intersection across all camera hosts."""
        local = self._system.remotes
        reported = await asyncio.gather(
            *(camera.remote_stores() for camera in self._hal.cameras.values()),
            return_exceptions=True,
        )
        available = {
            name
            for name, remote in local.items()
            if all(
                not isinstance(camera_stores, BaseException)
                and camera_stores.get(name) == remote_store_fingerprint(remote.connection)
                for camera_stores in reported
            )
        }
        self._remote_stores = {name: local[name] for name in sorted(available)}
        for camera_id, camera_stores in zip(self._hal.cameras, reported, strict=True):
            if isinstance(camera_stores, BaseException):
                logger.warning("Could not discover remote stores for camera %s: %s", camera_id, camera_stores)

    def _validate_startup(self) -> None:
        """Validate persisted state against hardware capabilities established by HAL."""
        violations = [
            *self._laser_modulation_violations(),
            *self._autosave_policy_violations(self._hal.device_interfaces),
            *self._profile_interface_violations(self._hal.device_interfaces),
            *self._signal_port_violations(),
            *self._stage_position_violations(),
        ]
        if violations:
            raise StartupError(violations)

    def _imaging_laser_ids(self) -> set[str]:
        imaging = self._store.value.imaging
        return {imaging.channels[ch].illumination for profile in imaging.profiles.values() for ch in profile.channels}

    def _laser_modulation_violations(self) -> list[Violation]:
        violations = []
        for device_id in sorted(self._imaging_laser_ids()):
            laser = self._hal.lasers.get(device_id)
            if laser is None:  # HAL reports unavailable or incorrectly classified devices.
                continue
            mode = laser.props.cache.get("modulation_mode")
            if mode is None or "digital" not in (mode.options or []):
                violations.append(
                    Violation(
                        code="imaging.laser.digital_unsupported",
                        msg=f"Imaging laser '{device_id}' must support digital modulation.",
                        loc=("hal", "illumination", device_id),
                    )
                )
        return violations

    def _autosave_policy_violations(self, interfaces: Mapping[str, DeviceInterface]) -> list[Violation]:
        """Reject explicit autosave names that cannot be persisted as writable properties."""
        topology = self._hal.topology
        groups = [(None, topology.devices), *((device_id, node.devices) for device_id, node in topology.nodes.items())]
        violations = []
        for node_id, devices in groups:
            for device_id, config in devices.items():
                interface = interfaces.get(device_id)
                if config.autosave == "*" or interface is None:
                    continue
                loc: ViolationLoc = ("hal", "devices", device_id, "autosave")
                if node_id is not None:
                    loc = ("hal", "nodes", node_id, "devices", device_id, "autosave")
                for index, name in enumerate(config.autosave):
                    info = interface.props.get(name)
                    if info is None or info.access != "rw":
                        violations.append(
                            Violation(
                                code="device.autosave.not_writable",
                                msg=f"Autosave requires a writable property: '{device_id}.{name}'.",
                                loc=(*loc, index),
                            )
                        )
        return violations

    def _profile_interface_violations(self, interfaces: Mapping[str, DeviceInterface]) -> list[Violation]:
        violations = []
        for profile_id, profile in self._store.value.imaging.profiles.items():
            profile_loc = ("state", "imaging", "profiles", profile_id)
            for device_id in profile.sync:
                interface = interfaces.get(device_id)
                if interface is not None and interface.kind != "signal_generator":
                    violations.append(
                        Violation(
                            code="imaging.profile.sync.not_signal_generator",
                            msg=f"Device '{device_id}' is a '{interface.kind}', not a signal generator.",
                            loc=(*profile_loc, "sync", device_id),
                        )
                    )

            for device_id, props in profile.props.items():
                interface = interfaces.get(device_id)
                if interface is None:
                    violations.append(
                        Violation(
                            code="imaging.profile.props.device_unavailable",
                            msg=f"Settings target device '{device_id}' is unavailable.",
                            loc=(*profile_loc, "props", device_id),
                        )
                    )
                    continue
                for prop in props:
                    info = interface.props.get(prop)
                    if info is None:
                        violations.append(
                            Violation(
                                code="imaging.profile.props.property_missing",
                                msg=f"Device '{device_id}' has no property '{prop}'.",
                                loc=(*profile_loc, "props", device_id, prop),
                            )
                        )
                    elif info.access != "rw":
                        violations.append(
                            Violation(
                                code="imaging.profile.props.property_read_only",
                                msg=f"Property '{device_id}.{prop}' is read-only.",
                                loc=(*profile_loc, "props", device_id, prop),
                            )
                        )

            for device_id, commands in profile.setup.items():
                interface = interfaces.get(device_id)
                if interface is None:
                    violations.append(
                        Violation(
                            code="imaging.profile.setup.device_unavailable",
                            msg=f"Setup target device '{device_id}' is unavailable.",
                            loc=(*profile_loc, "setup", device_id),
                        )
                    )
                    continue
                for index, command in enumerate(commands):
                    if command.attr not in interface.operations:
                        violations.append(
                            Violation(
                                code="imaging.profile.setup.command_missing",
                                msg=f"Device '{device_id}' has no command '{command.attr}'.",
                                loc=(*profile_loc, "setup", device_id, index, "attr"),
                            )
                        )
        return violations

    def _signal_port_violations(self) -> list[Violation]:
        """Check profile waveforms against ports discovered by HAL."""
        profiles = self._store.value.imaging.profiles
        violations = []
        for profile_id, profile in profiles.items():
            for device_id, signals in profile.sync.items():
                if (generator := self._hal.signal_generators.get(device_id)) is None:
                    continue
                ports = generator.ports.value
                for port in sorted(signals.waveforms.keys() - ports.keys()):
                    violations.append(
                        Violation(
                            code="imaging.profile.sync.port_missing",
                            msg=f"Signal generator '{device_id}' has no port '{port}'.",
                            loc=(
                                "state",
                                "imaging",
                                "profiles",
                                profile_id,
                                "sync",
                                device_id,
                                "waveforms",
                                port,
                            ),
                        )
                    )
        return violations

    def _stage_position_violations(self) -> list[Violation]:
        """Check task positions against the stage bounds validated by HAL."""
        stage = self._hal.stage
        limits: dict[str, tuple[float, float]] = {}
        for axis, handle in (("x", stage.x), ("y", stage.y), ("z", stage.z)):
            limits[axis] = (handle.lower_limit.value, handle.upper_limit.value)
        violations = []

        def check(value: float, axis: str, loc: ViolationLoc, label: str) -> None:
            lower, upper = limits[axis]
            if not lower <= value <= upper:
                violations.append(
                    Violation(
                        code="state.stage_position.out_of_bounds",
                        msg=f"{label} ({value}) is outside the {axis}-axis range [{lower}, {upper}].",
                        loc=loc,
                    )
                )

        task_indices = {task.id: index for index, task in enumerate(self._store.value.plan)}
        for volume_index, volume in enumerate(self._compute_volumes()):
            task_loc = ("state", "plan", task_indices[volume.task])
            label = f"Task '{volume.task}' volume {volume_index + 1}"
            check(volume.x, "x", (*task_loc, "xy"), f"{label} x")
            check(volume.y, "y", (*task_loc, "xy"), f"{label} y")
            check(volume.z_start, "z", (*task_loc, "z", "start"), f"{label} z start")
            check(volume.z_end, "z", (*task_loc, "z", "end"), f"{label} z end")
        return violations

    async def _refresh_device_props(self) -> None:
        """Best-effort hydration of every device's latest-successful property cache."""
        devices = list(self._hal.devices.items())
        results = await asyncio.gather(
            *(handle.props.refresh() for _, handle in devices),
            return_exceptions=True,
        )
        for (device_id, _), result in zip(devices, results, strict=True):
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                logger.warning("Could not refresh properties for device %s: %s", device_id, result)
                continue
            failed = [name for name, prop_result in result.results.items() if not prop_result.is_ok]
            if failed:
                logger.warning("Could not refresh properties %s for device %s", failed, device_id)

    def _build_channels(self) -> dict[str, Channel]:
        return {
            device_id: Channel(
                id=device_id,
                camera=self._hal.cameras[config.detection],
                laser=self._hal.lasers[config.illumination],
            )
            for device_id, config in self._store.value.imaging.channels.items()
        }

    def _device(self, device_id: str) -> DeviceHandle:
        try:
            return self._hal.devices[device_id]
        except KeyError:
            raise KeyError(f"Device '{device_id}' not found") from None

    def _channel_config(self, channel_id: str) -> ChannelConfig:
        return self._store.value.imaging.channels[channel_id]

    def _channel_for_camera(self, camera_id: str) -> str | None:
        for ch_id in self.active_profile.channels:
            config = self._store.value.imaging.channels.get(ch_id)
            if config is not None and config.detection == camera_id and ch_id in self._channels:
                return ch_id
        return None

    def _settable_devices(self) -> set[str]:
        return self._store.value.imaging.get_profile_settable_devices(
            self._active_profile_id.value,
            self._hal.topology,
        )

    def _ensure_not_busy(self, operation: str) -> None:
        if self._busy.value:
            raise InstrumentBusyError(f"Unable to {operation} while a capture is running")

    def _ensure_idle(self, operation: str) -> None:
        activity = self._activity.value
        if not isinstance(activity, IdleActivity):
            raise InstrumentBusyError(f"Unable to {operation} while {activity.kind} is running")

    async def _inhibit_laser_outputs(self) -> None:
        await _gather_hardware(*(laser.call("output_disable") for laser in self._hal.lasers.values()))

    @asynccontextmanager
    async def _pause_preview_for_reconfiguration(self) -> AsyncGenerator[None]:
        """Inhibit output and pause preview; resume with the preview channels only after success.

        Caller holds the lock.
        """
        was_previewing = isinstance(self._activity.value, PreviewActivity)
        if was_previewing:
            await self._stop_preview()
        await self._inhibit_laser_outputs()
        try:
            yield
        except BaseException:
            try:
                await self._inhibit_laser_outputs()
            except Exception:
                logger.exception("Failed to inhibit output after reconfiguration failure")
            raise
        if was_previewing:
            await self._start_preview()

    async def _start_preview(self) -> None:
        """Start preview for the preview channels. Caller holds ``self._lock``."""
        if not isinstance(self._activity.value, IdleActivity):
            logger.warning("Preview or Acquisition already running")
            return
        channels = self.active_channels
        chans = [channels[dev_id] for dev_id in self._preview_channels.value if dev_id in channels]
        if not chans:
            raise OperationRejectedError("No channels to preview")
        routing = self._hal.routing
        current = await asyncio.gather(*(dimension.current_route() for dimension in routing.values()))
        if unsettled := [device_id for device_id, route in zip(routing, current, strict=True) if route is None]:
            raise OperationRejectedError(
                f"Select a known, settled route before starting preview: {', '.join(unsettled)}"
            )
        self._preview_source_ids.clear()
        self._preview_positions.clear()

        try:
            await self._inhibit_laser_outputs()
            await _gather_hardware(*(ch.prepare_laser() for ch in chans))
            await _gather_hardware(*(ch.camera.start_preview() for ch in chans))
            await self._reset_preview()
            with suppress(NotImplementedError, RuntimeError):
                await self._hal.stage.scanning_axis.reset_ttl_stepper()
            await _gather_hardware(*(ch.enable_laser_output() for ch in chans))
            await self._start_signal_generators()
            await self._activity.set(PreviewActivity(channels=tuple(ch.id for ch in chans)))
        except BaseException:
            try:
                await self._teardown_preview(chans)
            except Exception:
                logger.exception("Preview startup cleanup failed")
            raise
        logger.info("Preview started (%d channels)", len(chans))

    async def _stop_preview(self) -> None:
        """Stop a running preview while retaining valid cached preview sources. Caller holds ``self._lock``.

        Does nothing unless preview is running, so it never ends a capture.
        """
        activity = self._activity.value
        if not isinstance(activity, PreviewActivity):
            return
        try:
            await self._teardown_preview([self._channels[dev_id] for dev_id in activity.channels])
        finally:
            await self._activity.set(IdleActivity())
        logger.info("Preview stopped")

    async def _teardown_preview(self, chans: Sequence[Channel]) -> None:
        """Inhibit output, stop generation, then stop the cameras; finish every step before reporting failures."""
        results = await asyncio.gather(*(ch.disable_laser_output() for ch in chans), return_exceptions=True)
        results.extend(await asyncio.gather(self._stop_signal_generators(), return_exceptions=True))
        results.extend(await asyncio.gather(*(ch.camera.stop_preview() for ch in chans), return_exceptions=True))
        if errors := [result for result in results if isinstance(result, BaseException)]:
            raise BaseExceptionGroup("Preview shutdown failed", errors)

    async def _reset_preview(self) -> None:
        """Invalidate preview, establish every new camera source identity, then resume delivery."""
        self._preview_source_ids.clear()
        self._preview_positions.clear()
        await self._stream_revision.set(self._stream_revision.value + 1)
        cameras = {channel.camera.id: channel.camera for channel in self.active_channels.values()}
        source_ids = await asyncio.gather(*(camera.reset_live_stream() for camera in cameras.values()))
        self._preview_source_ids = dict(zip(cameras, source_ids, strict=True))

    def _apply_viewport(self, channels: Mapping[str, Channel]) -> None:
        for ch_id, ch in channels.items():
            rot = self._hal.topology.detection[self._channel_config(ch_id).detection].rotation_deg
            ch.camera.live_viewport.update(self._viewport.to_sensor_space(rot) if rot else self._viewport)

    async def _subscribe_camera(self, cam_id: str, camera: AreaCameraHandle) -> None:
        async def forward_overview(frame: bytes) -> None:
            await self._emit_preview_frame(cam_id, LiveLayer.OVERVIEW, frame)

        async def forward_viewport(frame: bytes) -> None:
            await self._emit_preview_frame(cam_id, LiveLayer.VIEWPORT, frame)

        self._preview_unsubs.append(camera.subscribe("live", forward_overview))
        self._preview_unsubs.append(camera.subscribe("live_viewport", forward_viewport))

    async def _emit_preview_frame(self, camera_id: str, layer: LiveLayer, frame: bytes) -> None:
        """Reject stale camera streams, then map one packed source frame onto its active channel."""
        try:
            source = live_source_header(frame)
        except ValueError:
            logger.warning("Dropping invalid preview source packet from %s", camera_id, exc_info=True)
            return
        if source.camera_id != camera_id or source.source_stream_id != self._preview_source_ids.get(camera_id):
            return
        if (channel_id := self._channel_for_camera(camera_id)) is None:
            return
        position = self._preview_position(camera_id, source.frame_idx)
        await self._preview.emit((channel_id, layer, frame, position))

    def _preview_position(self, camera_id: str, frame_idx: int) -> StagePosition | None:
        positions = self._preview_positions.setdefault(camera_id, {})
        if frame_idx > max(positions, default=-1):
            stage = self._hal.stage
            position = None
            if not isinstance(self._activity.value, IdleActivity):
                with suppress(NotObservedError):
                    x, y, z = stage.x.position.value, stage.y.position.value, stage.z.position.value
                    if all(math.isfinite(value) for value in (x, y, z)):
                        position = StagePosition(x=x, y=y, z=z)
            positions[frame_idx] = position
            # Retain recent captures for late detail packets; never re-anchor an older unknown frame.
            if len(positions) > 16:
                del positions[min(positions)]
        return positions.get(frame_idx)

    def _routing_scope(self, dimension: str | None) -> list[str]:
        if dimension is None:
            return list(self._hal.routing)
        if dimension not in self._hal.routing:
            raise OperationRejectedError(f"No routing dimension '{dimension}'")
        return [dimension]

    async def _ensure_routes(self, routes: Mapping[str, str]) -> None:
        """Under the Instrument lock, select only unsettled or different routes."""
        if not routes:
            return
        requested = list(routes.items())
        current = await asyncio.gather(*(self._hal.routing[device_id].current_route() for device_id, _ in requested))
        routes = {
            device_id: route for (device_id, route), actual in zip(requested, current, strict=True) if actual != route
        }
        if not routes:
            return

        async with self._pause_preview_for_reconfiguration():
            await _gather_hardware(*(self._hal.routing[device_id].select(route) for device_id, route in routes.items()))

    async def _apply_profile(self, profile_id: str) -> None:
        """Drive hardware to a saved profile config and invalidate the previous preview stream.

        The hardware steps read the active profile via the Cell, so the id is set first and rolled back
        on failure — it always names the last fully-applied profile. Requires exclusive access, guaranteed
        either by holding ``self._lock`` (the ``set_active_profile`` path) or by a busy capture (the
        ``start_acquisition`` loop, where every other transition bails). A new profile previews all its channels.
        """
        if profile_id not in self._store.value.imaging.profiles:
            raise OperationRejectedError(f"No such profile '{profile_id}'")
        previous_id = self._active_profile_id.value
        await self._active_profile_id.set(profile_id)
        try:
            await self._reset_preview()
            await self._apply_filters()
            await self._apply_settings()
            await self._run_setup_commands()
            await self._apply_signals()
            self.update_viewport()
        except Exception:
            await self._active_profile_id.set(previous_id)
            raise
        if profile_id != previous_id:
            await self._preview_excluded.set(frozenset())

    async def _apply_settings(self) -> None:
        """Apply the active profile's saved settings. Caller owns the runtime transition."""
        profile = self.active_profile
        if invalid := set(profile.props) - self._settable_devices():
            msg = f"devices not settable for profile '{self._active_profile_id.value}': {sorted(invalid)}"
            raise OperationRejectedError(msg)
        for device_id in sorted(profile.props):
            props = profile.props[device_id]
            if props:
                result = await self._hal.devices[device_id].props.set(**props)
                if not result.is_ok:
                    failed = sorted(name for name, prop_result in result.results.items() if not prop_result.is_ok)
                    raise OperationRejectedError(f"Unable to apply properties {failed} to device '{device_id}'")
        coros = []
        for ch_id, ch in self.active_channels.items():
            roi = profile.rois.get(self._channel_config(ch_id).detection)
            coros.append(ch.camera.update_roi(roi) if roi is not None else ch.camera.reset_roi())
        await asyncio.gather(*coros)
        await self.fov.get()

    async def _apply_filters(self) -> None:
        desired: dict[str, str] = {}
        for ch_id in self.active_channels:
            desired.update(self._channel_config(ch_id).filters)
        await asyncio.gather(*(self._hal.fws[fw_id].move_to(label, wait=True) for fw_id, label in desired.items()))

    async def _apply_signals(self) -> None:
        for device_id, signals in self.active_profile.sync.items():
            await self._hal.signal_generators[device_id].load(signals)

    async def _start_signal_generators(self) -> None:
        handles = [self._hal.signal_generators[dev_id] for dev_id in self.active_profile.sync]
        await _gather_hardware(*(h.start() for h in handles))

    async def _stop_signal_generators(self) -> None:
        handles = [self._hal.signal_generators[dev_id] for dev_id in self.active_profile.sync]
        await _gather_hardware(*(h.stop() for h in handles))

    async def _run_setup_commands(self) -> None:
        for device_id, commands in self.active_profile.setup.items():
            result = await self._hal.devices[device_id].execute_many(commands)
            if not result.is_ok:
                failed = sorted(name for name, command_result in result.results.items() if not command_result.is_ok)
                raise OperationRejectedError(f"Setup commands {failed} failed for device '{device_id}'")

    async def _update_active_profile_config(self, profile: ProfileConfig) -> None:
        imaging = self._store.value.imaging
        profile_id = self._active_profile_id.value
        imaging = imaging.model_copy(update={"profiles": {**imaging.profiles, profile_id: profile}})
        await self._store.update(imaging=imaging)

    async def _autosave_properties(self, device_id: str, results: PropResults) -> None:
        """Persist selected user edits only; workflow writes use device handles directly."""
        selection = self._hal.topology.device_configs[device_id].autosave
        if not selection or device_id not in self._settable_devices():
            return
        interface = self._hal.device_interfaces[device_id]
        updates = {
            name: model.value
            for name, model in results.ok.items()
            if (info := interface.props.get(name)) is not None
            and info.access == "rw"
            and (selection == "*" or name in selection)
        }
        if updates:
            profile = self.active_profile
            props = {**profile.props, device_id: {**profile.props.get(device_id, {}), **updates}}
            await self._persist_device_edit(device_id, profile.model_copy(update={"props": props}))

    async def _persist_device_edit(self, device_id: str, profile: ProfileConfig) -> None:
        """Report persistence failures after an accepted hardware edit without rolling it back."""
        try:
            await self._update_active_profile_config(profile)
        except OSError as error:
            msg = f"Device '{device_id}' accepted the change, but profile settings could not be saved: {error}"
            raise SettingsPersistenceError(msg) from error

    async def _undoable_edit[T](
        self,
        label: str,
        prepare: Callable[[], T],
        write: Callable[[T], Awaitable[Change[T]]],
        *,
        edit_id: uuid.UUID | None = None,
    ) -> Change[T]:
        """Prepare, persist, and record under the undo/redo lock; return the writer's change.

        Writers return committed values and never record history or reacquire the lock.
        """
        async with self._lock:
            self._ensure_not_busy(label.lower())
            change = await write(prepare())
            await self._history.record(label, change, write, merge_key=edit_id)
            return change

    async def _write_routing_rule(self, dimension: str, rule: RoutingRule | None) -> Change[RoutingRule | None]:
        self._routing_scope(dimension)
        routing = dict(self._store.value.routing)
        before = routing.pop(dimension, None)
        if rule is not None:
            routing[dimension] = rule
        await self._store.update(routing=routing)
        return Change(before=before, after=self._store.value.routing.get(dimension))

    async def _write_profile(self, value: tuple[str, ProfilePatch]) -> Change[tuple[str, ProfilePatch]]:
        profile_id, patch = value
        imaging = self._store.value.imaging
        if profile_id not in imaging.profiles:
            raise OperationRejectedError(f"No such profile '{profile_id}'")
        profile = imaging.profiles[profile_id]
        before = ProfilePatch.model_validate(profile.model_dump(include=patch.model_fields_set))
        updated = profile.model_copy(update=patch.changes())
        await self._store.update(
            imaging=imaging.model_copy(update={"profiles": {**imaging.profiles, profile_id: updated}})
        )
        after = ProfilePatch.model_validate(
            self._store.value.imaging.profiles[profile_id].model_dump(include=patch.model_fields_set)
        )
        return Change(before=(profile_id, before), after=(profile_id, after))

    async def _write_channel(self, channel_id: str, patch: ChannelPatch) -> Change[ChannelPatch]:
        imaging = self._store.value.imaging
        if channel_id not in imaging.channels:
            raise OperationRejectedError(f"No such channel '{channel_id}'")
        channel = imaging.channels[channel_id]
        before = ChannelPatch.model_validate(channel.model_dump(include=patch.model_fields_set))
        updated = channel.model_copy(update=patch.changes())
        await self._store.update(
            imaging=imaging.model_copy(update={"channels": {**imaging.channels, channel_id: updated}})
        )
        after = ChannelPatch.model_validate(
            self._store.value.imaging.channels[channel_id].model_dump(include=patch.model_fields_set)
        )
        return Change(before=before, after=after)

    async def _write_output(self, patch: WriterPatch) -> Change[WriterPatch]:
        before = WriterPatch.model_validate(self._store.value.output.model_dump(include=patch.model_fields_set))
        await self._store.update(output=self._store.value.output.model_copy(update=patch.changes()))
        after = WriterPatch.model_validate(self._store.value.output.model_dump(include=patch.model_fields_set))
        return Change(before=before, after=after)

    async def _write_metadata(self, metadata: dict[str, Any]) -> Change[dict[str, Any]]:
        state = self._store.value
        try:
            validated = state.metadata_cls.model_validate(metadata).model_dump()
        except ValidationError as e:
            raise OperationRejectedError("; ".join(err["msg"] for err in e.errors())) from e
        await self._store.update(metadata=validated)
        return Change(before=state.metadata, after=self._store.value.metadata)

    async def _write_plan(self, plan: list[AcquisitionTask]) -> Change[list[AcquisitionTask]]:
        before = self._store.value.plan
        await self._store.update(plan=plan)
        return Change(before=before, after=self._store.value.plan)

    async def _write_task(self, task: AcquisitionTask) -> Change[AcquisitionTask]:
        plan = list(self._store.value.plan)
        for index, current in enumerate(plan):
            if current.id == task.id:
                plan[index] = task
                await self._store.update(plan=plan)
                return Change(before=current, after=self._store.value.plan[index])
        raise OperationRejectedError(f"No such task '{task.id}'")

    def _compute_preview_channels(self) -> tuple[str, ...]:
        """Active-profile channels the user has not turned off for preview."""
        # A preset replaces the profiles a moment before the active profile follows.
        profile = self._store.value.imaging.profiles.get(self._active_profile_id.value)
        if profile is None:
            return ()
        excluded = self._preview_excluded.value
        return tuple(dev_id for dev_id in profile.channels if dev_id not in excluded)

    def _compute_profile_fovs(self) -> dict[str, dict[str, Bounds]]:
        """Resolve each saved profile ROI into specimen-space detection FOVs."""
        imaging = self._store.value.imaging
        fovs: dict[str, dict[str, Bounds]] = {}
        for profile_id, profile in imaging.profiles.items():
            profile_fovs: dict[str, Bounds] = {}
            for channel_id in profile.channels:
                channel = imaging.channels.get(channel_id)
                if channel is None:
                    continue
                camera_id = channel.detection
                if camera_id in profile_fovs:
                    continue
                camera = self._hal.cameras.get(camera_id)
                if camera is None:
                    continue
                sensor = camera.sensor.value
                pixel_size, sensor_size = sensor.pixel_um, sensor.size_px
                roi = profile.rois.get(camera_id)
                x, y, width_px, height_px = (
                    (roi.x, roi.y, roi.w, roi.h) if roi is not None else (0, 0, sensor_size.x, sensor_size.y)
                )
                path = self._hal.topology.detection[camera_id]
                factor = pixel_size / path.magnification
                cx = (x + width_px / 2 - sensor_size.x / 2) * factor.x
                cy = (y + height_px / 2 - sensor_size.y / 2) * factor.y
                width, height = width_px * factor.x, height_px * factor.y
                match path.rotation_deg % 360:
                    case 90:
                        cx, cy, width, height = -cy, cx, height, width
                    case 180:
                        cx, cy = -cx, -cy
                    case 270:
                        cx, cy, width, height = cy, -cx, height, width
                profile_fovs[camera_id] = Bounds(
                    min=Point2D(x=cx - width / 2, y=cy - height / 2),
                    max=Point2D(x=cx + width / 2, y=cy + height / 2),
                )
            fovs[profile_id] = profile_fovs
        return fovs

    async def _compute_current_fov(self) -> tuple[float, float]:
        if not self._hal.cameras:
            raise RuntimeError("Instrument is not open")
        detection = self._hal.topology.detection
        fovs: list[tuple[float, float]] = []
        for ch_id, channel in self.active_channels.items():
            frame_area = await channel.camera.frame_area_um.get()
            path = detection[self._channel_config(ch_id).detection]
            w, h = frame_area.x / path.magnification, frame_area.y / path.magnification
            if path.rotation_deg % 180 != 0:
                w, h = h, w
            fovs.append((w, h))
        active_id = self._active_profile_id.value
        if fovs:
            if not all(f == fovs[0] for f in fovs):
                logger.warning("Profile '%s' cameras disagree on FOV; using bounding box", active_id)
            return (max(w for w, _ in fovs), max(h for _, h in fovs))

        envelope = Bounds.envelope(self.profile_fovs.value.get(active_id, {}).values())
        return (0.0, 0.0) if envelope is None else (envelope.width, envelope.height)

    def _compute_volumes(self) -> list[PlannedVolume]:
        """Resolve persisted task definitions into ordered executable volumes."""
        state = self._store.value
        fovs = self.profile_fovs.value
        planned_volumes = []
        for task in state.plan:
            bounds = [bound for profile_id in task.profiles for bound in fovs.get(profile_id, {}).values()]
            tile_width = min((bound.width for bound in bounds), default=0.0)
            tile_height = min((bound.height for bound in bounds), default=0.0)
            positions = resolve_xy(
                task.xy,
                width=tile_width,
                height=tile_height,
                traversal=task.traversal,
            )
            resolved = [
                (
                    point,
                    resolve_z(task.z, point),
                    state.resolve_routes(self._hal.topology, x=point.x, y=point.y),
                )
                for point in positions
            ]
            if task.iteration is IterationOrder.POSITION_MAJOR:
                ordered = ((point, z, routes, profile) for point, z, routes in resolved for profile in task.profiles)
            else:
                ordered = ((point, z, routes, profile) for profile in task.profiles for point, z, routes in resolved)
            planned_volumes.extend(
                PlannedVolume(
                    task=task.id,
                    profile=profile,
                    x=point.x,
                    y=point.y,
                    z_start=z.start,
                    z_step=state.imaging.profiles[profile].z_step,
                    z_end=z.end,
                    routes=routes,
                )
                for point, z, routes, profile in ordered
            )
        return planned_volumes

    async def _update_acquisition(
        self,
        manifest: AcquisitionManifest,
        *,
        volume_index: int | None = None,
        phase: AcquisitionPhase | None = None,
        frames_captured: int | None = None,
    ) -> ActiveAcquisition:
        capture = self._capture_activity()
        current = capture.acquisition
        if current is None:
            raise RuntimeError("cannot update acquisition state when no run is active")
        if current.id != manifest.id:
            raise RuntimeError("active acquisition does not match the running manifest")
        updated = ActiveAcquisition(
            id=current.id,
            manifest_revision=manifest.revision,
            volume_index=current.volume_index if volume_index is None else volume_index,
            phase=current.phase if phase is None else phase,
            frames_captured=current.frames_captured if frames_captured is None else frames_captured,
        )
        await self._activity.set(capture.model_copy(update={"acquisition": updated}))
        return updated

    def _capture_activity(self) -> CaptureActivity:
        activity = self._activity.value
        if not isinstance(activity, CaptureActivity):
            raise RuntimeError("no capture is running")
        return activity

    async def _execute_acquisition(self, manifest: AcquisitionManifest) -> None:
        """Execute every volume in a running manifest and finalize the acquisition."""
        try:
            for volume_index in range(len(manifest.volumes)):
                manifest = await self._execute_volume(manifest, volume_index)
            manifest = await self._records.acquisitions.complete_acquisition(manifest.id)
            await self._update_acquisition(manifest)
            logger.info(
                "Acquisition complete: %d volumes → %s",
                len(manifest.volumes),
                self._system.resolve_storage(
                    _new_storage(manifest.storage), PurePosixPath(manifest.storage.path)
                ).target,
            )
        except asyncio.CancelledError:
            try:
                manifest = await self._records.acquisitions.cancel_acquisition(manifest.id)
                await self._update_acquisition(manifest)
            except Exception:
                logger.exception("Failed to persist cancellation for acquisition %s", manifest.id)
            raise
        except Exception as error:
            try:
                manifest = await self._records.acquisitions.fail_acquisition(manifest.id, error)
                await self._update_acquisition(manifest)
            except Exception:
                logger.exception("Failed to persist failure for acquisition %s", manifest.id)
            logger.exception("Acquisition aborted")
        finally:
            self._acq_task = None
            # Free each camera's writer ring (workers + ~hundreds of GB shared memory) now the run is
            # over — it's kept resident across volumes for reuse, but not indefinitely afterward. The
            # next acquisition re-allocates it cold. Runs on completion, failure, or cancellation.
            released = await asyncio.gather(
                *(cam.release_writer() for cam in self._hal.cameras.values()), return_exceptions=True
            )
            for cam_id, result in zip(self._hal.cameras, released, strict=True):
                if isinstance(result, BaseException):
                    logger.warning("release_writer failed for %s: %r", cam_id, result)
            await self._activity.set(IdleActivity())
            try:
                await self._records.logs.close_acquisition_window(manifest.id)
            except Exception:
                logger.exception("Failed to close the log window for acquisition %s", manifest.id)

    async def _execute_volume(self, manifest: AcquisitionManifest, volume_index: int) -> AcquisitionManifest:
        """Execute and persist the complete lifecycle of one manifest volume.

        Cleanup inhibits laser output, stops DAQ generation, resets the stepper, and finalizes writers.
        """
        volume = manifest.volumes[volume_index]
        manifest = await self._records.acquisitions.start_volume(manifest.id, volume_index=volume_index)
        await self._update_acquisition(
            manifest,
            volume_index=volume_index,
            phase=AcquisitionPhase.CONFIGURING,
            frames_captured=0,
        )
        settings = self._store.value.output
        channels = {
            dev_id: self._channels[dev_id] for dev_id in self._store.value.imaging.profiles[volume.profile].channels
        }
        scanning_axis = self._hal.stage.scanning_axis
        num_frames = volume.frames_total
        batch_frames = settings.batch_frames
        subpath = PurePosixPath(
            "volumes",
            f"{volume_index + 1:06d}",
            volume.profile,
        )
        frames_done = 0
        capture_error: BaseException | None = None
        try:
            await self._inhibit_laser_outputs()
            await self._apply_profile(volume.profile)
            await _gather_hardware(*(ch.prepare_laser() for ch in channels.values()))
            await self._update_acquisition(manifest, phase=AcquisitionPhase.POSITIONING)
            await _gather_hardware(
                self._hal.stage.x.move_to(volume.x, wait=True),
                self._hal.stage.y.move_to(volume.y, wait=True),
                self._hal.stage.z.move_to(volume.z_start, wait=True),
            )
            await self._update_acquisition(manifest, phase=AcquisitionPhase.CONFIGURING)
            async with self._lock:
                await self._ensure_routes(volume.routes)
            await scanning_axis.configure_ttl_stepper(TTLStepperConfig(step_mode=StepMode.RELATIVE))
            await scanning_axis.queue_relative_move(volume.z_step)
            init_coros = []
            for ch_id, ch in channels.items():
                config = self._channel_config(ch_id)
                magnification = self._hal.topology.detection[config.detection].magnification
                transform = await _stack_transform(ch.camera, num_frames, volume.z_step, magnification)
                init_coros.append(
                    ch.camera.open_image(
                        storage=_new_storage(manifest.storage),
                        subpath=PurePosixPath(manifest.storage.path) / subpath / ch_id,
                        transform=transform,
                        settings=settings,
                    )
                )
            opened = await _gather_hardware(*init_coros)
            locations = {
                ch: _LEGACY_LOCATION.validate_python(loc.model_dump()) for ch, loc in zip(channels, opened, strict=True)
            }
            await self._activity.set(self._capture_activity().model_copy(update={"channels": tuple(channels)}))
            await self._reset_preview()
            manifest = await self._records.acquisitions.register_datasets(
                manifest.id,
                volume_index=volume_index,
                locations=locations,
            )
            await self._update_acquisition(manifest)

            await self._update_acquisition(manifest, phase=AcquisitionPhase.CAPTURING)

            for batch_idx in range(math.ceil(num_frames / batch_frames)):
                frames_in_batch = min(batch_frames, num_frames - batch_idx * batch_frames)
                # begin_batch waits for a free writer slot and arms the camera before returning,
                # so the signal generator is safe to fire once these resolve.
                await _gather_hardware(*(ch.camera.begin_batch(frames_in_batch) for ch in channels.values()))
                if batch_idx == 0:
                    await _gather_hardware(*(ch.enable_laser_output() for ch in channels.values()))
                await self._start_signal_generators()
                while True:
                    states = await asyncio.gather(*(ch.camera.capture_state() for ch in channels.values()))
                    if all(state is CaptureState.DONE for state in states):
                        break
                    await asyncio.sleep(0.05)
                await self._stop_signal_generators()
                done = min((batch_idx + 1) * batch_frames, num_frames)
                frames_done = done
                await self._update_acquisition(manifest, frames_captured=done)
        except BaseException as error:
            capture_error = error

        active = self._capture_activity().acquisition
        if active is not None and active.phase is not AcquisitionPhase.STOPPING:
            await self._update_acquisition(manifest, phase=AcquisitionPhase.FINALIZING)
        cleanup_errors = await self._teardown_capture(list(channels.values()), scanning_axis)
        if capture_error is None and not cleanup_errors:
            manifest = await self._records.acquisitions.complete_volume(manifest.id, volume_index=volume_index)
            await self._update_acquisition(manifest)
            logger.info("Captured %d frames: task %s / profile %s", num_frames, volume.task, volume.profile)
            return manifest

        location_status = LocationStatus.FAILED if cleanup_errors else LocationStatus.AVAILABLE
        dataset_status = DatasetStatus.PARTIAL if frames_done else DatasetStatus.FAILED
        try:
            terminalize = (
                self._records.acquisitions.cancel_volume
                if isinstance(capture_error, asyncio.CancelledError)
                else self._records.acquisitions.fail_volume
            )
            manifest = await terminalize(
                manifest.id,
                volume_index=volume_index,
                dataset_status=dataset_status,
                location_status=location_status,
            )
            await self._update_acquisition(manifest)
        except Exception:
            logger.exception("Failed to persist volume failure for task %s / profile %s", volume.task, volume.profile)

        if capture_error is not None:
            for error in cleanup_errors:
                logger.error(
                    "Cleanup also failed for task %s / profile %s", volume.task, volume.profile, exc_info=error
                )
            raise capture_error.with_traceback(capture_error.__traceback__)
        raise ExceptionGroup(
            f"capture cleanup failed for task {volume.task} / profile {volume.profile}", cleanup_errors
        )

    async def _teardown_capture(self, chans: list[Channel], scanning_axis: ContinuousAxisHandle) -> list[Exception]:
        """Inhibit output, stop DAQ, reset the stepper, then drain and close every writer.

        Attempt every cleanup step and report failures so the caller cannot mark the volume complete.

        Close runs in the background on each node; this polls ``capture_state`` until every camera
        reports ``CLOSED``. Each poll is a short RPC, so a hung/dead node surfaces via its timeout
        rather than blocking cleanup indefinitely.
        """

        def _report(label: str, results: list[Any], *, collect: bool = False) -> list[Exception]:
            errors: list[Exception] = []
            for ch, result in zip(chans, results, strict=True):
                if isinstance(result, BaseException):
                    logger.error("cleanup: %s failed for %s", label, ch.id, exc_info=result)
                    if collect:
                        errors.append(result if isinstance(result, Exception) else RuntimeError(str(result)))
            return errors

        errors = _report(
            "disable_laser_output",
            await asyncio.gather(*(ch.disable_laser_output() for ch in chans), return_exceptions=True),
            collect=True,
        )
        try:
            await self._stop_signal_generators()
        except Exception as error:
            logger.exception("cleanup: stopping signal generators failed")
            errors.append(error)
        with suppress(NotImplementedError, RuntimeError):
            await scanning_axis.reset_ttl_stepper()
        close_results = await asyncio.gather(*(ch.camera.close_image() for ch in chans), return_exceptions=True)
        errors.extend(_report("close_image", close_results, collect=True))
        pending = [ch for ch, result in zip(chans, close_results, strict=True) if not isinstance(result, BaseException)]
        while pending:
            states = await asyncio.gather(*(ch.camera.capture_state() for ch in pending), return_exceptions=True)
            still_closing = []
            for ch, state in zip(pending, states, strict=True):
                if isinstance(state, BaseException):
                    logger.error("cleanup: close_image failed for %s", ch.id, exc_info=state)
                    errors.append(state if isinstance(state, Exception) else RuntimeError(str(state)))
                elif state is not CaptureState.CLOSED:
                    still_closing.append(ch)
            pending = still_closing
            if pending:
                await asyncio.sleep(0.05)
        return errors
