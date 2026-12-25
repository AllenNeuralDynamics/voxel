import asyncio
import inspect
import logging
import math
from collections.abc import AsyncGenerator, Callable, Collection, Hashable, Mapping, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from types import get_original_bases
from typing import TYPE_CHECKING, Any, ClassVar, TypeVar, Unpack, cast, get_args, get_origin

import numpy as np
from pydantic import SerializeAsAny
from pydantic_core import to_jsonable_python
from rigup.activity import ActivityInfo, ActivityScheduler, Resource
from rigup.build import dependencies
from rigup.device import PropResults, Result
from rigup.device.handle import NotObservedError
from rigup.interface import OperationInfo, OperationParamsError, action, bind_operations, failsafe, query
from vxlib.asyncio import gather_all, spawn
from vxlib.domain.metadata import MetadataSchema
from vxlib.domain.storage import FolderLayout, PathTemplate
from vxlib.history import Change, HistoryState, UndoHistory
from vxlib.imaging import StagePosition
from vxlib.issues import Alert, Issue, KeyPath, Level, NotFoundError, Problem, Problems, RejectedError, error_chain
from vxlib.reactivity import AsyncComputed, Cell, Computed, Emitter, Readable, Subscribable
from vxlib.schema import FrozenModel, RandomId, TopicModel
from vxlib.units import Quantity
from vxlib.vector import Span

from vxl.acquisition import AcquisitionRecorder
from vxl.devices.axes.continuous.base import ContinuousAxisHandle
from vxl.devices.axes.discrete.base import DiscreteAxisState
from vxl.devices.axes.discrete.handle import DiscreteAxisHandle
from vxl.devices.base import DeviceId, DeviceType
from vxl.devices.camera.base import WriteFailure, WriteFailureKind
from vxl.devices.signals.generator.base import Cycle, InputEdges, OwnClock, SampleEnvelope
from vxl.errors import StartupError
from vxl.instrument.codes import FileIssueCode, ProfileIssueCode, StorageIssueCode, TaskIssueCode
from vxl.instrument.config import InstrumentConfig
from vxl.instrument.geometry import camera_frame
from vxl.instrument.hal import HAL, DeviceView
from vxl.instrument.interface import InstrumentInterface, check_operations
from vxl.instrument.live import Box, LiveRelay, LiveView, Plane, planes_of
from vxl.instrument.samples import Tuned, render, tune, tuning
from vxl.instrument.signals import Timeline, TuningField
from vxl.instrument.state import (
    InstrumentState,
    MetadataSchemaChoice,
    PositionRule,
    Power,
    PowerMode,
    Profile,
    ProfileDeviceFields,
    ProfileId,
    StageFollowRule,
    Task,
    TaskId,
)
from vxl.instrument.store import ABSENT, InstrumentStore, Merge, StateValues
from vxl.live import LiveSourceEmission, LiveStreamEnded, LiveViewport
from vxl.machine import Machine
from vxl.optics import AxisPosition, SpecimenAxis
from vxl.storage import StorageSpec
from vxl.wiring import WireName

if TYPE_CHECKING:
    from vxlib.imaging import Transform

    from vxl.instrument.folder import InstrumentFolder

logger = logging.getLogger(__name__)

_OPEN_EDIT: ContextVar["Instrument.StateEdit | None"] = ContextVar("open_edit", default=None)
"""The state edit that the current command is inside, which an edit opened in it joins."""

_STORAGE_CHECK_WAIT_S = 30.0
"""How long the write check waits for 1 camera. A camera's own S3 check gives up sooner: this is for a node that does
not answer at all."""

type StorageTarget = tuple[StorageSpec, frozenset[DeviceId]]
"""What the write check needs: the storage with its store's address, and the cameras of the plan."""

type WriteFailures = tuple[StorageTarget | None, Mapping[DeviceId, WriteFailure]]
"""The storage target that the write check last checked, and each camera that could not write, with why."""


def _write_failure_message(camera: DeviceId, storage: StorageSpec, kind: WriteFailureKind) -> str:
    """What is wrong when ``camera`` cannot write to ``storage``, and what to do about its kind of failure."""
    remote = storage.remote
    store = remote.store if remote is not None else "its computer's storage folder"
    match kind:
        case WriteFailureKind.NO_ANSWER:
            return f"{camera}: {store} does not answer. Check the network and the store's address."
        case WriteFailureKind.ACCESS_DENIED:
            return f"{camera}: the keys on its computer cannot write to {store}. Ask who runs {store} for write access."
        case WriteFailureKind.NO_BUCKET if remote is not None:
            return f"{camera}: {store} has no bucket {remote.root.partition('/')[0]}. Pick another root."
        case WriteFailureKind.NO_FOLDER:
            return f"{camera} cannot write to {store}. Check that the folder exists and that Voxel may write to it."
        case _:
            return f"{camera} cannot write to {store}."


class AcquisitionFolders(FrozenModel):
    """Where a run writes under the storage root, with ``/`` between levels: its own folder, and the folder of each
    task of the plan, which starts with it."""

    run: str
    tasks: dict[TaskId, str]


class MetadataPreview(FrozenModel):
    """How many tasks lose values, overall and for each field on the current form."""

    tasks: int
    fields: dict[str, int]


class Untuned(FrozenModel):
    """Why a tuning knob turns no number now, for a reason of the running instrument. A reason of the saved state is
    an alert instead."""

    reason: str


type TuningView = dict[DeviceId, dict[WireName, dict[TuningField, Tuned | Untuned]]]
"""The tuning knobs of the active profile, by generator, wire and field. A knob with a problem in the saved state is
left out."""


class RenderedWire(FrozenModel):
    """1 wire's samples in the asked part of a cycle: the sharp shape its signal asks for, the smooth shape the device
    can follow, both in the wire's unit (in V for a follow), and the volts on its pin."""

    ideal: SampleEnvelope
    smooth: SampleEnvelope
    volts: SampleEnvelope


class RenderedTimeline(FrozenModel):
    """The samples of each wire in 1 timeline, the start and end of each signal in seconds, and the problems of the
    timeline, with ``loc`` inside it. A signal that the timeline's own checks reject has no samples, and one whose
    edges cannot be placed has no window."""

    wires: dict[WireName, RenderedWire]
    windows: dict[WireName, Span]
    problems: tuple[Problem, ...]


class InstrumentView[C: InstrumentConfig, S: InstrumentState](TopicModel, frozen=True):
    """The open instrument as a screen sees it: its ``rig.yaml``, its saved state and default state, the next edit to
    undo and to redo, the profile its devices are set to, the power mode in use, what runs, its devices, the live
    image, the name of the operation that runs now, what is wrong now, the tuning knobs of the active profile, and
    whether the storage check runs. ``config`` and the states keep every field of the kind of instrument. A kind with
    more to show adds fields in its own class."""

    config: SerializeAsAny[C]
    state: SerializeAsAny[S]
    default_state: SerializeAsAny[S]
    history: HistoryState
    active_profile: ProfileId
    power_mode: PowerMode
    activities: tuple[SerializeAsAny[ActivityInfo], ...]
    devices: dict[DeviceId, DeviceView]
    live: LiveView
    operation: str | None
    alerts: tuple[Alert, ...]
    tuning: TuningView
    storage_checking: bool


class Instrument[C: InstrumentConfig, S: InstrumentState, V: InstrumentView = InstrumentView[C, S]]:
    """An instrument: its files, its devices, and the scheduler that lets 1 command at a time use them. A kind of
    instrument names its config and state classes in its own class line, such as
    ``Microscope(Instrument[SPIMConfig, SPIMState])``; they are kept as ``config_cls`` and ``state_cls``. It adds
    its own commands and activities, and adds to a command of this class by running ``super()`` inside its own command
    with the same ``requires``. An instrument command requires what an activity was built from (a device whose setup it
    changes, the store when it changes the saved state), so the activity restarts or refuses it; a device's own
    commands and property writes never touch an activity, and its queries and failsafes skip the scheduler.

    1 profile is active: the first profile until another is selected. A command that changes which profile the
    devices are set to touches ``active_profile``, so an activity that holds it restarts around the change. The
    power mode says which powers of the active profile are in use: the dim ones until it is set."""

    config_cls: ClassVar[type[InstrumentConfig]]
    state_cls: ClassVar[type[InstrumentState]]
    view_cls: ClassVar[type[InstrumentView[Any, Any]]] = InstrumentView
    operations: ClassVar[Mapping[str, OperationInfo]] = {}

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for base in get_original_bases(cls):
            if get_origin(base) is Instrument:
                args = get_args(base)
                if not any(isinstance(arg, TypeVar) for arg in args):  # a base that is still generic names none
                    cls.config_cls, cls.state_cls, *view = args
                    if view:
                        cls.view_cls = view[0]
        if hasattr(cls, "state_cls"):  # a kind that still has type parameters has no state class to check against
            cls.operations = check_operations(cls, cls.state_cls)

    def __init__(
        self,
        folder: "InstrumentFolder[C, S]",
        *,
        recorder: AcquisitionRecorder,
        machine: Machine,
    ) -> None:
        """Construct the instrument of ``folder`` without opening hardware. Raise :class:`StartupError` when the
        folder has a fatal problem, and :class:`TypeError` when another class runs it. A rig with no ``id`` is
        refused: :meth:`InstrumentFolder.instrument` writes one first. Its errors are issues of the open instrument,
        which refuse a start."""
        config, default = folder.rig.model, folder.default.model
        if (blocking := folder.problems.fatal()) or config is None or default is None:
            raise StartupError(blocking)
        if config.id is None:
            msg = f"{folder.home / 'rig.yaml'} has no id"
            raise StartupError([Problem(code=FileIssueCode.RIG_NO_ID, msg=msg, loc=("rig", "id"), level=Level.FATAL)])
        if folder.kind is not None and not isinstance(self, folder.kind):
            raise TypeError(f"{folder.home} is run by {folder.kind.__name__}, not by {type(self).__name__}")
        self._config = config
        self._id: RandomId = config.id
        self._name = folder.name
        self._store = InstrumentStore(folder.home, config, default, folder.state.model or default)
        self._recorder = recorder
        self._machine = machine
        self._hal = HAL(config, folder.name)
        self._scheduler = ActivityScheduler(self._devices_resource_map(config))
        self._history = UndoHistory()
        self._operations = bind_operations(self)
        self._active_profile = Cell[ProfileId](next(iter(self._store.value.profiles)))
        self._power_mode = Cell[PowerMode]("dim")
        self._live_frames = Emitter[LiveSourceEmission | LiveStreamEnded]()
        self._live_view = Cell(LiveView())
        self._schema_read: tuple[MetadataSchemaChoice, MetadataSchema] | None = None
        self._live: LiveRelay | None = None
        self._planes: Computed[tuple[Plane, ...]] | None = None
        self._boxes: dict[DeviceId, Box | None] = {}
        self._alerts: Computed[tuple[Alert, ...]] | None = None
        self._tuning: Computed[TuningView] | None = None
        self._view: Computed[V] | None = None
        self._storage_target = Computed[StorageTarget | None](self._store, fn=self._work_out_storage_target)
        self._write_failures = AsyncComputed[WriteFailures](
            self._storage_target, initial=(None, {}), fn=self._check_writes
        )

    @property
    def name(self) -> str:
        """The name of the instrument's folder, without its ``.voxel`` suffix."""
        return self._name

    @property
    def config(self) -> C:
        """The instrument's ``rig.yaml``."""
        return self._config

    @property
    def view(self) -> Readable[V]:
        """The instrument as a screen sees it: everything about it that changes, and its config. It changes when any
        part of it changes."""
        if self._view is None:
            sources = self._view_sources()
            view_cls = cast("type[V]", self.view_cls)
            self._view = Computed[V](
                *sources.values(),
                fn=lambda: view_cls(config=self._config, **{name: source.value for name, source in sources.items()}),
            )
        return self._view

    @property
    def live(self) -> Subscribable[LiveSourceEmission | LiveStreamEnded]:
        """Each live frame of every camera, unopened: its camera, layer, packed bytes, and the stage position for it.
        A camera's frames are no longer valid once its :class:`LiveStreamEnded` comes."""
        return self._live_frames

    @action(on="viewport", verb="update")
    async def update_viewport(self, cameras: Sequence[DeviceId], box: Box | None) -> None:
        """Zoom the live image of ``cameras`` to ``box``, a box in their shared plane in µm from the stage position;
        ``None`` shows each whole picture. Each camera keeps its part of the box until the next zoom, also after new
        streams or new planes. Refused when the cameras do not lie in 1 plane. It changes only what the live image
        shows, so it waits for no command and restarts no activity: the latest zoom wins."""
        planes = self._live_view.value.planes
        if not any(set(cameras) <= plane.pictures.keys() for plane in planes):
            raise RejectedError(f"{', '.join(sorted(cameras))} do not lie in 1 plane.")
        self._boxes.update(dict.fromkeys(cameras, box))
        self._apply_boxes(cameras)

    # === Open, close, stop ===

    async def open(self) -> None:
        """Open the devices, check them, and set them to the active profile. Raise :class:`StartupError` with every
        problem found, such as a saved position that names a slot that its device does not have."""
        async with self._scheduler.run("opening instrument", requires=()):
            await self._hal.open()
            if errors := (await self._open_problems()).errors():
                await self._hal.close()
                raise StartupError(errors.as_fatal())
            # Read each stage axis once, so the first live frames already have a position: until a streamed
            # position arrives, an axis that is not read has none. An axis that fails stays unknown.
            await asyncio.gather(*(axis.position.get() for axis in self._hal.stage.values()), return_exceptions=True)
            self._live = LiveRelay(self._hal.area_cameras, self._cached_stage, self._live_frames)
            self._live.start()
            hal = self._hal
            triggers = [
                self._active_profile,
                *(view for camera in hal.area_cameras.values() for view in (camera.sensor, camera.roi)),
                *(router.state for router in hal.routers.values()),
            ]
            self._planes = Computed(*triggers, fn=self._work_out_planes)
            self._planes.subscribe(self._on_planes)
            await self._apply_profile(self._active_profile.value)
            spawn(self._write_failures.refresh(), name="storage check", log=logger)

    async def close(self) -> None:
        """End every activity, then turn off every laser and close the devices."""
        async with self._scheduler.run("closing instrument", requires=()):
            try:
                await self._scheduler.stop_all()
            finally:
                if self._planes is not None:
                    self._planes.close()
                    self._planes = None
                self._write_failures.close()
                self._boxes.clear()
                if self._live is not None:
                    await self._live.reset({})  # each stream ends, so its readers drop its frames
                    self._live.stop()
                    self._live = None
                await self._history.clear()
                await self._hal.close()

    @failsafe(verb="stop")
    async def stop(self) -> None:
        """End every activity, then run every failsafe of every device. It never waits for the running command."""
        await self._scheduler.stop_all()
        await self._hal.stop()

    # === Devices ===

    async def get_device_properties(self, device_id: DeviceId, names: Collection[str] | None = None) -> PropResults:
        """Read the named properties of a device, or each property it has when ``names`` is left out."""
        handle = self._hal.device(device_id)
        if names is None:
            return await handle.props.refresh()
        return await handle.props.get(*names)

    async def set_device_properties(self, device_id: DeviceId, properties: Mapping[str, Any]) -> PropResults:
        """Write properties of a device. Save each value that the device accepted into the active profile, as the
        device reports it, when the device is on the profile's light paths and the property is on its autosave list.
        A save cannot be undone. It waits for the command before it, and touches only the saved state."""
        async with self._scheduler.run(f"setting {device_id} {', '.join(properties)}", requires={self._store}):
            results = await self._hal.device(device_id).props.set(**properties)
            active = self._active_profile.value
            profile = self._store.value.profiles[active]
            kept = self._config.autosave.get(device_id, [])
            accepted = {
                name: result.unwrap().value
                for name, result in results.results.items()
                if result.is_ok and (kept == "*" or name in kept)
            }
            if accepted and device_id in profile.path_nodes(self._config):
                await self._store.update({("profiles", active, "props", device_id): Merge(accepted)})
            return results

    async def execute_device_command(
        self,
        device_id: DeviceId,
        command: str,
        args: Sequence[Any] = (),
        kwargs: Mapping[str, Any] | None = None,
    ) -> Result[Any]:
        """Run a command of a device. A query or a failsafe runs at once. An action waits for the command before it,
        and is refused while an activity that cannot restart holds the device; it never restarts one."""
        handle = self._hal.device(device_id)
        info = (await handle.interface()).operations.get(command)
        if info is not None and info.intent in ("query", "failsafe"):
            return await handle.execute(command, *args, **dict(kwargs or {}))
        async with self._scheduler.run(f"running {device_id} {command}", requires={device_id}, restart=False):
            return await handle.execute(command, *args, **dict(kwargs or {}))

    @action(on="stage", verb="move")
    async def move_stage(
        self,
        *,
        x: float | None = None,
        y: float | None = None,
        z: float | None = None,
        wait: bool = False,
    ) -> None:
        """Move the given stage axes, in micrometers. Raise :class:`RejectedError`, and move no axis, when a position
        is outside the limits of its axis."""
        stage = self.config.stage
        moves: dict[SpecimenAxis, float] = {
            axis: value for axis, value in zip(stage.axes(), (x, y, z), strict=True) if value is not None
        }
        where = ", ".join(f"{axis} {value:g} µm" for axis, value in moves.items())
        async with self._scheduler.run(f"moving stage to {where}", requires={stage.device(axis) for axis in moves}):
            for axis, value in moves.items():
                limits = await self._hal.stage[axis].get_limits()
                if not limits.low <= value <= limits.high:
                    reach = f"{limits.low:g}..{limits.high:g} µm"
                    raise RejectedError(f"The stage cannot go to {value:g} µm on {axis} (it can go to {reach}).")
            await asyncio.gather(*(self._hal.stage[axis].move_to(value, wait=wait) for axis, value in moves.items()))

    @query(on="stage", verb="position")
    async def stage_position(self) -> dict[SpecimenAxis, float]:
        """Where the stage is, in micrometers, by specimen axis."""
        stage = self._hal.stage
        at = await gather_all(*(axis.position.get() for axis in stage.values()), message="read the stage")
        return dict(zip(stage, at, strict=True))

    # === Folders ===

    @query(on="acquisition", verb="folders")
    async def acquisition_folders(self, name: str | None = None) -> AcquisitionFolders:
        """Where a run named ``name`` writes when it starts now. The start time is not known yet, so it shows as
        ``{start time}``."""
        run, inside, _ = self._folders(name, None)
        return AcquisitionFolders(
            run=run.as_posix(), tasks={task: (run / folder).as_posix() for task, folder in inside.items()}
        )

    def _folders(
        self, name: str | None, started: datetime | None
    ) -> tuple[PurePosixPath, dict[TaskId, PurePosixPath], Problems]:
        """The run's folder, the folder of each task inside it, and each folder name that cannot be written: too
        long, or a level that a task leaves empty. The task
        folder can name the task's specimen and its metadata fields. Every template takes the local time when the run
        started; without one, the time shows as ``{start time}``."""
        state = self._store.value
        layout = state.folder_layout
        run_values = {
            PathTemplate.START_TIME: started,
            PathTemplate.ACQUISITION: name,
            PathTemplate.INSTRUMENT: self._name,
        }
        placeholders = {PathTemplate.START_TIME: "{start time}"} if started is None else None
        run = PathTemplate(layout.run_folder).fill(run_values, placeholders)
        inside_template = PathTemplate(layout.task_folder)
        problems, inside = Problems(), {}
        for index, task in enumerate(state.plan):
            specimen = None if task.sample is None else task.sample.name
            task_values = {**task.metadata, **run_values, PathTemplate.TASK: task.id, PathTemplate.SAMPLE: specimen}
            folder = inside_template.fill(task_values, placeholders)
            inside[task.id] = folder
            if len(folder.parts) < inside_template.depth:
                problems.add(
                    TaskIssueCode.TASK_FOLDER_EMPTY, f"{task.id}: a level of its folder is left empty.", "plan", index
                )
            limit = PathTemplate.MAX_LEVEL_BYTES
            if long := next((level for level in (*run.parts, *folder.parts) if len(level.encode()) > limit), None):
                msg = f"{task.id}: folder name '{long[:40]}…' is over {limit} bytes."
                problems.add(TaskIssueCode.TASK_FOLDER_LONG, msg, "plan", index)
        return run, inside, problems

    # === Profiles ===

    @action(on="profiles", key="profile_id", verb="select")
    async def select_profile(self, profile_id: ProfileId) -> None:
        """Set the devices to a profile, and make it the active one. When a step fails, the active profile stays as it
        was."""
        async with self._scheduler.run(f"selecting profile {profile_id}", requires=self._profile_requires(profile_id)):
            await self._apply_profile(profile_id)

    @action(on="profiles", verb="apply")
    async def apply_profile(self) -> None:
        """Set the devices to the active profile again, such as after an undo changed it."""
        profile_id = self._active_profile.value
        async with self._scheduler.run(f"applying profile {profile_id}", requires=self._profile_requires(profile_id)):
            await self._apply_profile(profile_id)

    @action(on="devices", key="device_id", verb="save_to_profile")
    async def save_to_profile(self, device_id: DeviceId, properties: Sequence[str]) -> None:
        """Save the value that a device last reported for each named property into the active profile, as 1 edit.
        The ``position`` of an axis goes to the profile's positions. No device changes. Raise :class:`NotFoundError`
        when the device has not reported a property, and :class:`RejectedError` for a property that cannot be set,
        the position of a stage axis, and a slot with no label."""
        async with self._state_edit("Save to profile") as edit:
            self._hal.device(device_id)
            view = self._hal.device_views.value[device_id]
            found = {name: self._last_value(view, name) for name in properties}
            if missing := sorted(name for name, value in found.items() if value is None):
                raise NotFoundError(f"'{device_id}' has not reported {', '.join(missing)}.")
            values: dict[KeyPath, Any] = {}
            active = self._active_profile.value
            if "position" in found:
                position = cast("tuple[Any, float | None]", found.pop("position"))[0]
                if device_id in self._config.stage.devices().values():
                    raise RejectedError(f"'{device_id}' is a stage axis: a profile does not set its position.")
                if "labels" in view.props and not isinstance(position, str):
                    raise RejectedError(f"'{device_id}' is at slot {position}, which has no label.")
                values["profiles", active, "positions", device_id] = position
            if fixed := sorted(name for name in found if view.interface.props[name].access != "rw"):
                raise RejectedError(f"'{device_id}' cannot set {', '.join(fixed)}, so a profile cannot hold them.")
            if found:
                props = {name: to_jsonable_python(value[0]) for name, value in found.items() if value is not None}
                values["profiles", active, "props", device_id] = Merge(props)
            if values:
                await edit.record(values)

    @action(on="profiles", key="profile_id", verb="update_device")
    async def update_profile_device(
        self, profile_id: ProfileId, device_id: DeviceId, **fields: Unpack[ProfileDeviceFields]
    ) -> None:
        """Replace the given saved entries of 1 device in a profile, as 1 edit: its props, its position, its setup
        commands. An empty value, or a ``None`` position, removes the entry. No device changes. Raise
        :class:`NotFoundError` when there is no such profile or device."""
        async with self._state_edit("Update profile device") as edit:
            if profile_id not in self._store.value.profiles:
                raise NotFoundError(
                    f"No profile '{profile_id}'.", code=ProfileIssueCode.PROFILE_NOT_FOUND, loc=("profiles", profile_id)
                )
            if device_id not in self._config.all_devices:
                raise NotFoundError(f"Device '{device_id}' not found.")
            at = ("profiles", profile_id)
            values: dict[KeyPath, Any] = {}
            if "props" in fields:
                values[*at, "props", device_id] = fields["props"] or ABSENT
            if "position" in fields:
                values[*at, "positions", device_id] = ABSENT if fields["position"] is None else fields["position"]
            if "setup" in fields:
                values[*at, "setup", device_id] = fields["setup"] or ABSENT
            if values:
                await edit.record(values)

    @action(on="devices", key="device_id", verb="restore_from_profile")
    async def restore_from_profile(self, device_id: DeviceId, properties: Sequence[str]) -> None:
        """Set each named property of a device to the value that the active profile has for it; ``position`` moves an
        axis to the profile's position. It cannot be undone. Raise :class:`NotFoundError` when the profile has no
        value for a property."""
        handle = self._hal.device(device_id)
        async with self._scheduler.run(f"restoring {device_id} from profile", requires={device_id}):
            profile = self._store.value.profiles[self._active_profile.value]
            wanted = {**profile.props.get(device_id, {})}
            if device_id in profile.positions:
                wanted["position"] = profile.positions[device_id]
            if missing := sorted(set(properties) - wanted.keys()):
                raise NotFoundError(f"The active profile has no {', '.join(missing)} for '{device_id}'.")
            if "position" in properties:
                await self._move_axis(device_id, wanted["position"])
            if props := {name: wanted[name] for name in properties if name != "position"}:
                results = await handle.props.set(**props)
                if failed := results.errors:
                    raise RejectedError(
                        [
                            Problem(
                                code=RejectedError.code,
                                msg=f"'{device_id}' refused '{name}'.",
                                loc=(name,),
                                cause=chain,
                            )
                            for name, chain in sorted(failed.items())
                        ]
                    )

    @action(on="generators", key="generator", verb="set_timeline")
    async def set_generator_timeline(self, generator: DeviceId, timeline: Timeline) -> None:
        """Load a timeline into a signal generator, and save it into the active profile. Then set what controls each
        laser and modulator, as the timelines now say. The profile's checks run first, so a timeline that does not fit
        is refused before the generator changes. A save cannot be undone."""
        async with self._scheduler.run(
            f"setting {generator} timeline", requires={generator, self._store, self._active_profile}
        ):
            await self._load_timeline(generator, timeline)

    @query(on="generators", key="generator", verb="render")
    async def render_timeline(
        self, generator: DeviceId, profile_id: ProfileId, span: Span | None = None, points: int = 4096
    ) -> RenderedTimeline:
        """The samples of each wire in the timeline that a profile gives a signal generator, and the problems of that
        timeline. ``span`` is the part of 1 cycle to send, in s (the whole cycle by default), in at most ``points``
        groups. Raise :class:`NotFoundError` when there is no such profile or it has no timeline for the
        generator."""
        profile = self._store.value.profiles.get(profile_id)
        if profile is None:
            raise NotFoundError(
                f"No profile '{profile_id}'.", code=ProfileIssueCode.PROFILE_NOT_FOUND, loc=("profiles", profile_id)
            )
        if (timeline := profile.timelines.get(generator)) is None:
            raise NotFoundError(f"The profile '{profile_id}' has no timeline for '{generator}'.")
        wires = self._config.wiring.outputs(generator)
        problems = timeline.problems(wires)
        rendered = await asyncio.to_thread(render, timeline, wires)
        if not problems.errors():
            problems = rendered.problems
        rate, first, stop = float(timeline.sample_rate), 0, timeline.samples
        if span is not None:
            first, stop = max(0, int(span.low * rate)), min(stop, math.ceil(span.high * rate))

        def envelope(values: np.ndarray) -> SampleEnvelope:
            return SampleEnvelope.of(values, first, stop, points)

        return RenderedTimeline(
            wires={
                name: RenderedWire(
                    ideal=envelope(samples.ideal), smooth=envelope(samples.smooth), volts=envelope(samples.volts)
                )
                for name, samples in rendered.wires.items()
            },
            windows=timeline.windows(),
            problems=tuple(problems),
        )

    @action(on="generators", key="generator", verb="set_tuning_knob")
    async def set_tuning_knob(self, generator: DeviceId, wire: WireName, field: TuningField, value: float) -> float:
        """Set 1 number of the signal on ``wire`` in the active profile's timeline of a signal generator, as a tuning
        knob does, and give back the value applied. ``value`` is in the field's fixed unit, and is fitted as
        :func:`~vxl.instrument.samples.tune` says. The timeline is then loaded and saved as
        :meth:`set_generator_timeline` does. A save cannot be undone."""
        async with self._scheduler.run(
            f"setting {generator} {wire} {field} to {value:g}", requires={generator, self._store, self._active_profile}
        ):
            volts = await self._hal.signal_generator(generator).get_voltage_range()
            timeline = self._store.value.profiles[self._active_profile.value].timelines.get(generator)
            if timeline is None:
                raise RejectedError(f"The active profile has no timeline for '{generator}'.")
            try:
                wires = self._config.wiring.outputs(generator)
                tuned, applied = tune(timeline, wires, wire=wire, field=field, value=value, volts=volts)
            except ValueError as error:
                raise RejectedError(str(error)) from None
            await self._load_timeline(generator, tuned)
            return applied

    async def _update_profile(self, profile_id: ProfileId, fields: Mapping[str, object], allowed: type) -> None:
        """Change fields of a profile as 1 edit. ``allowed`` is the kind's ``ProfileFields`` subclass, which names the
        fields an update may change."""
        async with self._state_edit("Update profile") as edit:
            if unknown := sorted(fields.keys() - (allowed.__required_keys__ | allowed.__optional_keys__)):
                raise RejectedError(f"An update cannot change {unknown} of a profile.")
            if profile_id not in self._store.value.profiles:
                problems = Problems()
                problems.add(ProfileIssueCode.PROFILE_NOT_FOUND, f"No profile '{profile_id}'.", "profiles", profile_id)
                raise NotFoundError(problems)
            await edit.record({("profiles", profile_id, name): value for name, value in fields.items()})

    async def _add_task(self, task: Task) -> None:
        """Initialize omitted metadata from the pinned schema and append the task as one edit."""
        async with self._state_edit("Add task") as edit:
            if "metadata" not in task.model_fields_set:
                task = task.model_copy(update={"metadata": self._schema().defaults()})
            await edit.record({("plan",): [*self._store.value.plan, task]})

    async def _update_task(
        self, task_id: TaskId, fields: Mapping[str, object], allowed: type, *, edit_id: str | None = None
    ) -> None:
        """Change fields of a task as 1 edit. It keeps its place in the plan. ``allowed`` is the kind's
        ``TaskFields`` subclass, which names the fields an update may change."""
        async with self._state_edit("Update task", edit_id=edit_id) as edit:
            if unknown := sorted(fields.keys() - (allowed.__required_keys__ | allowed.__optional_keys__)):
                raise RejectedError(f"An update cannot change {unknown} of a task.")
            index = self._task_index(task_id)
            await edit.record({("plan", index, name): value for name, value in fields.items()})

    async def _update_task_metadata(self, task_id: TaskId, fields: Mapping[str, Any]) -> None:
        """Change fields of the metadata of a task as 1 edit, checked against the metadata type version. A group is
        changed field by field: the fields of it that are not named keep their values, and a ``None`` value clears a
        field. A required field may stay empty until Start."""
        async with self._state_edit("Update task metadata") as edit:
            index = self._task_index(task_id)
            schema = self._schema()
            metadata = schema.merged(self._store.value.plan[index].metadata, fields)
            if found := schema.draft_problems(metadata):
                problems = Problems()
                for path, msg in found:
                    problems.add(
                        TaskIssueCode.TASK_METADATA_INVALID, f"{task_id}: {msg}", "plan", index, "metadata", *path
                    )
                raise RejectedError(problems)
            await edit.record({("plan", index, "metadata"): metadata})

    async def _rename_task(self, task_id: TaskId, new_id: TaskId) -> None:
        """Give a task another id, as 1 edit. It keeps its place in the plan; a taken or malformed id is refused."""
        if new_id == task_id:
            self._task_index(task_id)
            return
        async with self._state_edit("Rename task") as edit:
            await edit.record({("plan", self._task_index(task_id), "id"): new_id})

    async def _remove_tasks(self, task_ids: Sequence[TaskId]) -> None:
        """Remove tasks from the plan, as 1 edit."""
        async with self._state_edit("Remove tasks") as edit:
            plan = self._store.value.plan
            if unknown := sorted(set(task_ids) - {task.id for task in plan}):
                raise NotFoundError(f"No task {', '.join(repr(task_id) for task_id in unknown)}.")
            await edit.record({("plan",): [task for task in plan if task.id not in task_ids]})

    async def _reorder_tasks(self, task_ids: Sequence[TaskId]) -> None:
        """Put the tasks of the plan in the order of ``task_ids``, which names each task 1 time."""
        async with self._state_edit("Reorder tasks") as edit:
            tasks = {task.id: task for task in self._store.value.plan}
            if sorted(task_ids) != sorted(tasks):
                raise RejectedError("The new order must name each task of the plan 1 time.")
            await edit.record({("plan",): [tasks[task_id] for task_id in task_ids]})

    def _task_index(self, task_id: TaskId) -> int:
        """The place of a task in the plan. Raise ``NotFoundError`` when there is no such task."""
        for index, task in enumerate(self._store.value.plan):
            if task.id == task_id:
                return index
        raise NotFoundError(f"No task '{task_id}'.")

    @action(on="positions", key="device_id", verb="set")
    async def set_position_rule(
        self,
        device_id: DeviceId,
        rule: PositionRule,
        *,
        edit_id: str | None = None,
    ) -> None:
        """Set how a device gets its position for every profile: always 1 position, or by following the stage. While
        the instrument is open, raise :class:`RejectedError` for a position that the device cannot take, as an open
        does."""
        async with self._state_edit("Set position rule", edit_id=edit_id) as edit:
            if self._live is not None:
                state = self._store.value
                candidate = state.model_copy(update={"positions": {**state.positions, device_id: rule}})
                if errors := Problems(
                    p for p in self._settings_problems(candidate) if p.loc[:2] == ("positions", device_id)
                ):
                    raise RejectedError(errors)
            await edit.record({("positions", device_id): rule})

    # === Light ===

    @action(on="lights", key="device", verb="set_power")
    async def set_power(self, device: DeviceId, value: float) -> None:
        """Set the full power of a laser or a modulator in the active profile, in the device's own unit, and save it.
        When the profile has 1 power for each position of a device, set the one for the position it is at now."""
        await self._edit_power("full", device, value)

    @action(on="lights", key="device", verb="set_dim_power")
    async def set_dim_power(self, device: DeviceId, value: float) -> None:
        """Set the dim power of a laser or a modulator in the active profile, as :meth:`set_power` does."""
        await self._edit_power("dim", device, value)

    @action(on="lights", verb="set_power_mode")
    async def set_power_mode(self, mode: PowerMode) -> None:
        """Use the full or the dim powers. A running preview changes at once."""
        async with self._scheduler.run(f"setting power mode to {mode}", requires={self._power_mode}):
            await self._apply_powers(self._store.value.profiles[self._active_profile.value], mode)
            await self._power_mode.set(mode)

    @failsafe(on="lights", verb="off")
    async def lights_off(self) -> None:
        """Make every light dark: no light reaches the sample, and a laser whose light something after it stops stays
        on. A running preview goes dark and keeps running."""
        async with self._scheduler.run("turning lights off", requires=()):
            await self._hal.lights_off()

    @failsafe(on="lasers", verb="off")
    async def lasers_off(self) -> None:
        """Turn off every laser and modulator, and close every shutter. A running preview goes dark and keeps
        running."""
        async with self._scheduler.run("turning lasers off", requires=()):
            await self._hal.lasers_off()

    # === Saved state ===

    @query(on="metadata", verb="preview_schema")
    async def preview_metadata_schema(self, metadata_schema: MetadataSchemaChoice) -> MetadataPreview:
        """Show the effects of changing metadata type without editing the plan."""
        current = self._schema()
        plan = self._fit_plan(MetadataSchema(metadata_schema.body))
        fields: dict[str, int] = {}
        tasks = 0
        for old, new in zip(self._store.value.plan, plan, strict=True):
            replaced = current.replaced_fields(old.metadata, new.metadata)
            if replaced:
                tasks += 1
                for label in dict.fromkeys(replaced):
                    fields[label] = fields.get(label, 0) + 1
        return MetadataPreview(tasks=tasks, fields=fields)

    @action(on="metadata", verb="set_schema")
    async def set_metadata_schema(self, metadata_schema: MetadataSchemaChoice) -> None:
        """Make the task metadata fit another metadata type version of the lab, as a window chose it from the types
        that the station offers. Each task keeps the metadata that fits it."""
        async with self._state_edit("Change the metadata type") as edit:
            plan = self._fit_plan(MetadataSchema(metadata_schema.body))
            await edit.record({("metadata_schema",): metadata_schema, ("plan",): plan})

    @action(on="folder_layout", verb="set")
    async def set_folder_layout(self, folder_layout: FolderLayout) -> None:
        """Change how the next run names its folders without editing the plan."""
        async with self._state_edit("Change the folder layout") as edit:
            await edit.record({("folder_layout",): folder_layout})

    @action(on="storage", verb="set")
    async def set_storage(self, storage: StorageSpec) -> None:
        """Choose where the next run writes: a store of the lab with its address, as a window chose it from the lab's
        stores, or each computer's own storage. The storage checks run again in the background, and each failure is
        an alert."""
        async with self._state_edit("Choose storage") as edit:
            await edit.record({("storage",): storage})

    @action(on="storage", verb="refresh_check")
    async def refresh_storage_check(self) -> None:
        """Check again that each camera of the plan can write to the storage, for example after its computer got new
        keys, and return once the alerts show the result."""
        await self._write_failures.refresh()

    @action(on="defaults", verb="restore")
    async def restore_default_state(self, paths: Sequence[KeyPath] | None = None) -> None:
        """Set the state at each key path back to the default state, or each field that can be a default. A path
        names a field, or a part of it, such as ``("profiles", "gfp")``. A key that the defaults do not have leaves
        the state. With a restored metadata type, each task keeps the metadata that fits it."""
        async with self._state_edit("Restore the default state") as edit:
            values = self._store.default_values(paths)
            if ("metadata_schema",) in values:
                restored = MetadataSchemaChoice.model_validate(values["metadata_schema",])
                values["plan",] = self._fit_plan(MetadataSchema(restored.body))
            await edit.record(values)

    @action(on="defaults", verb="save")
    async def save_as_default_state(self, paths: Sequence[KeyPath] | None = None) -> None:
        """Save the state at each key path as the default state, or each field that can be a default. A path names a
        field, or a part of it, such as ``("profiles", "gfp")``. The file is backed up first."""
        async with self._scheduler.run("saving default state", requires={self._store}):
            await self._store.save_as_default_state(paths)

    @action(on="history", verb="undo")
    async def undo(self) -> None:
        """Undo the last edit of the state. No device changes."""
        async with self._scheduler.run("undoing", requires={self._store}):
            await self._history.undo()

    @action(on="history", verb="redo")
    async def redo(self) -> None:
        """Do again the last edit that was undone. No device changes."""
        async with self._scheduler.run("redoing", requires={self._store}):
            await self._history.redo()

    # === For a kind of instrument: to use/extends ===

    def _view_sources(self) -> dict[str, Readable[Any]]:
        """Each changing field of :attr:`view`, by its name there. A kind of instrument with more to show adds its
        own fields to these."""
        if self._alerts is None:
            triggers = (*self._issue_triggers(), self._scheduler.operation)
            self._alerts = Computed[tuple[Alert, ...]](*triggers, initial=(), fn=self._work_out_alerts)
        if self._tuning is None:
            triggers = (self._store, self._active_profile, self._hal.device_views)
            self._tuning = Computed[TuningView](*triggers, fn=self._work_out_tuning)
        return {
            "state": self._store,
            "default_state": self._store.default_state,
            "history": self._history.state,
            "active_profile": self._active_profile,
            "power_mode": self._power_mode,
            "activities": self._scheduler.activities,
            "devices": self._hal.device_views,
            "live": self._live_view,
            "operation": self._scheduler.operation,
            "alerts": self._alerts,
            "tuning": self._tuning,
            "storage_checking": self._write_failures.running,
        }

    def _work_out_tuning(self) -> TuningView:
        """Each tuning knob of the active profile, with its number as :func:`~vxl.instrument.samples.tuning` gives
        it. The volts a generator can put out are the ``voltage_range`` it last reported."""
        profile = self._store.value.profiles[self._active_profile.value]
        views = self._hal.device_views.value
        knobs: TuningView = {}
        for knob in profile.tuning_knobs:
            if (timeline := profile.timelines.get(knob.generator)) is None:
                continue
            reported = views[knob.generator].props.get("voltage_range") if knob.generator in views else None
            if reported is None or reported.value is None:
                found: Tuned | Untuned = Untuned(reason=f"'{knob.generator}' has not reported its voltage range")
            else:
                try:
                    found = tuning(
                        timeline,
                        self._config.wiring.outputs(knob.generator),
                        wire=knob.wire,
                        field=knob.field,
                        volts=Span(*reported.value),
                    )
                except (ValueError, TypeError):
                    continue
            knobs.setdefault(knob.generator, {}).setdefault(knob.wire, {})[knob.field] = found
        return knobs

    def _issue_triggers(self) -> tuple[Readable[Any], ...]:
        """What :meth:`_live_issues` reads. A kind of instrument whose issues read more adds it to these."""
        return (self._store, self._active_profile, self._hal.device_views, self._write_failures)

    def _start_errors(self) -> Problems:
        """The issues now that refuse a start, worked out again rather than taken from the view."""
        return Problems(Problem(**issue.model_dump()) for issue in self._live_issues() if issue.level >= Level.ERROR)

    def _live_issues(self) -> list[Issue]:
        """What is wrong with the running instrument now: the problems of its state, such as a task outside the
        specimen range, each required metadata field a task leaves empty, and a warning for each property and each
        position that the active profile sets and that the device last reported with another value. A number differs
        when it is off by more than half of the property's step. A kind of instrument adds its own issues to these."""
        profile = self._store.value.profiles[self._active_profile.value]
        views = self._hal.device_views.value
        wanted: dict[tuple[DeviceId, str], Any] = {
            (device, name): value for device, props in profile.props.items() for name, value in props.items()
        }
        wanted.update({(device, "position"): position for device, position in profile.positions.items()})
        issues: list[Issue] = [
            *self._store.value.problems(self._config),
            *self._metadata_problems(),
            *self._settings_problems(self._store.value),
            *self._storage_problems(),
        ]
        for (device, name), value in wanted.items():
            if device not in views or (found := self._last_value(views[device], name)) is None:
                continue
            live, step = found
            if isinstance(value, int | float) and isinstance(live, int | float) and not isinstance(value, bool):
                tolerance = step / 2 if step else 1e-9 * max(1.0, abs(value))
                same = math.isclose(value, live, abs_tol=tolerance)
            else:
                same = to_jsonable_python(value) == to_jsonable_python(live)
            if not same:
                now, saved = (f"{v:g}" if isinstance(v, float) else str(v) for v in (live, value))
                msg = f"{device}: {name} is {now}, but the profile saves {saved}."
                loc = ("devices", device, "props", name)
                issues.append(
                    Issue(code=ProfileIssueCode.DEVICE_INCONSISTENT_WITH_PROFILE, level=Level.WARNING, msg=msg, loc=loc)
                )
        return issues

    @staticmethod
    def _last_value(view: DeviceView, name: str) -> tuple[Any, float | None] | None:
        """The value of a property that a device last reported, with its step. The ``position`` of an axis with named
        slots is in its ``state``: the label of its slot, or the number of a slot that has no label. ``None`` when
        the device has not reported it, or is between slots."""
        if name == "position" and view.interface.kind == DeviceType.DISCRETE_AXIS and "state" in view.props:
            state = DiscreteAxisState.model_validate(view.props["state"].value)
            if state.slot is None:
                return None
            return (state.slot if state.position is None else state.position), None
        prop = view.props.get(name)
        return None if prop is None else (prop.value, prop.step)

    def _work_out_alerts(self, previous: tuple[Alert, ...]) -> tuple[Alert, ...]:
        """The alerts now, each with the time it began. They stay as they were while an operation runs: a device
        differs from its profile for a moment while a profile is applied."""
        if self._scheduler.operation.value is not None:
            return previous
        since = {(alert.code, alert.loc): alert.since for alert in previous}
        now = datetime.now(UTC)
        return tuple(
            Alert(**issue.model_dump(), since=since.get((issue.code, issue.loc), now)) for issue in self._live_issues()
        )

    async def _apply_profile(
        self, profile_id: ProfileId, *, positions: Mapping[DeviceId, AxisPosition] | None = None
    ) -> None:
        """Darken the lights, set device positions, properties, setup commands, timelines and powers, then activate
        the profile and end the old streams. A plan supplies the resolved positions for a visit. Live use resolves
        them at the current stage position. Refuse an invalid power before any device changes."""
        state = self._store.value
        profile = state.profiles[profile_id]
        hal = self._hal
        ranges = await hal.light_power_ranges()
        problems = Problems()
        for device, power in profile.power.items():
            if device in ranges:
                problems += power.problems(*ranges[device]).under(device)
            else:
                problems.add(
                    ProfileIssueCode.PROFILE_POWER_NOT_DIMMABLE, f"'{device}' is not a laser or a modulator.", device
                )
        if errors := problems.errors().under("profiles", profile_id, "power"):
            raise RejectedError(errors)
        skipped = {problem.loc for problem in self._settings_problems(state)}
        at = ("profiles", profile_id)
        await hal.lights_off()
        if positions is None:
            positions = {
                device: position
                for device, position in state.positions_at(await self.stage_position(), {}).items()
                if ("positions", device) not in skipped
            } | {
                device: position
                for device, position in profile.positions.items()
                if (*at, "positions", device) not in skipped
            }
        await gather_all(*(self._move_axis(device, position) for device, position in positions.items()), message="move")
        for device, props in profile.props.items():
            settable = {name: value for name, value in props.items() if (*at, "props", device, name) not in skipped}
            if settable:
                results = await hal.device(device).props.set(**settable)
                if failed := results.errors:
                    raise RejectedError(
                        [
                            Problem(
                                code=RejectedError.code,
                                msg=f"'{device}' refused '{name}' of profile '{profile_id}'.",
                                loc=(*at, "props", device, name),
                                cause=chain,
                            )
                            for name, chain in sorted(failed.items())
                        ]
                    )
        for device, commands in profile.setup.items():
            known = [command for index, command in enumerate(commands) if (*at, "setup", device, index) not in skipped]
            if known and (failed := (await hal.device(device).execute_many(known)).errors):
                raise RejectedError(
                    [
                        Problem(
                            code=RejectedError.code,
                            msg=f"The setup command '{name}' of profile '{profile_id}' failed on '{device}'.",
                            loc=(*at, "setup", device),
                            cause=chain,
                        )
                        for name, chain in sorted(failed.items())
                    ]
                )
        await self._load_profile_timelines(profile)
        await self._apply_light(profile)
        await self._active_profile.set(profile_id)
        await self._reset_live(())

    async def _reset_live(self, cameras: Collection[DeviceId]) -> None:
        """Start a new live stream on each of ``cameras`` and end every other: older frames are no longer valid."""
        if self._live is None:
            return
        await self._live.reset({dev_id: self._hal.area_camera(dev_id) for dev_id in cameras})
        planes = () if self._planes is None else self._planes.value
        await self._live_view.set(LiveView(stream_revision=self._live_view.value.stream_revision + 1, planes=planes))
        self._apply_boxes(self._boxes)

    async def _on_planes(self, _planes: tuple[Plane, ...]) -> None:
        """The pictures moved: frames from before are no longer valid, so each camera that has a stream gets a new
        one."""
        await self._reset_live(() if self._live is None else self._live.streaming)

    def _work_out_planes(self) -> tuple[Plane, ...]:
        """The planes of the active profile's cameras, with each router where it last said it is, or where the
        profile puts it while it has not said or is between slots. A camera that no light path reaches, whose paths
        disagree on the magnification, or that has not reported its sensor and region yet has no picture."""
        hal, profile = self._hal, self._store.value.profiles[self._active_profile.value]
        positions: dict[str, AxisPosition] = dict(profile.positions)
        for device_id, router in hal.routers.items():
            try:
                position = router.state.value.position
            except NotObservedError:
                continue
            if position is not None:
                positions[device_id] = position
        frames: dict[DeviceId, Transform] = {}
        for camera in profile.lights():
            try:
                axes = self._config.camera_axes(camera, positions)
                handle = hal.area_camera(camera)
                sensor, roi = handle.sensor.value, handle.roi.value
            except (KeyError, ValueError, NotFoundError, NotObservedError):
                continue
            frames[camera] = camera_frame(axes, sensor, roi)  # binning changes a pixel's size, not the place
        return planes_of(frames)

    def _apply_boxes(self, cameras: Collection[DeviceId]) -> None:
        """Send each of ``cameras`` its part of its last box. A camera that its box does not touch is left as it is."""
        pictures = {
            camera: picture for plane in self._live_view.value.planes for camera, picture in plane.pictures.items()
        }
        for camera in cameras:
            if camera not in pictures or camera not in self._boxes:
                continue
            box = self._boxes[camera]
            viewport = LiveViewport() if box is None else pictures[camera].viewport(box)
            if viewport is not None:
                self._hal.area_camera(camera).live_viewport.update(viewport)

    def _cached_stage(self) -> StagePosition | None:
        """Where the stage last said it is, without asking it, so a frame never waits for the stage. ``None`` while
        an axis has not said yet."""
        try:
            at = [self._hal.stage[axis].position.value for axis in ("x", "y", "z")]
        except NotObservedError:
            return None
        return StagePosition(x=at[0], y=at[1], z=at[2]) if all(math.isfinite(value) for value in at) else None

    def _profile_requires(self, profile_id: ProfileId) -> set[Resource]:
        """What applying a profile touches: the active profile, the devices it uses, the devices the instrument sets,
        and every laser. Raise :class:`NotFoundError` when there is no such profile."""
        profile = self._store.value.profiles.get(profile_id)
        if profile is None:
            raise NotFoundError(
                f"No profile '{profile_id}'.", code=ProfileIssueCode.PROFILE_NOT_FOUND, loc=("profiles", profile_id)
            )
        config = self._config
        lasers = {source for source in config.optics.sources() if source in config.all_devices}
        devices = self._profile_devices(profile) | set(self._store.value.positions) | lasers
        return {self._active_profile, *devices}

    @dataclass(eq=False, repr=False)
    class StateEdit:
        """1 undoable edit of the saved state, inside its command. Each record saves at once, so the command reads the
        latest state; the edit keeps each path's value before its first record and after its last."""

        _store: InstrumentStore[Any]
        before: dict[KeyPath, Any] = field(default_factory=dict)
        after: dict[KeyPath, Any] = field(default_factory=dict)

        async def record(self, values: StateValues) -> None:
            """Set the value at each key path of the state, and add the change to this edit."""
            change = await self._store.update(values)
            for path, value in change.before.items():
                self.before.setdefault(path, value)
            self.after.update(change.after)

    @asynccontextmanager
    async def _state_edit(
        self,
        label: str,
        *,
        requires: Collection[Resource] = (),
        edit_id: Hashable | None = None,
    ) -> AsyncGenerator[StateEdit]:
        """Run a command that touches the store and each resource in ``requires``, and give the edit that records its
        changes. An edit opened inside another joins it. When the outermost block ends, its changes are 1 step of the
        history, merged with the step before when both have the same ``edit_id``; when the block raises, each path
        goes back to its value before the edit."""
        if (joined := _OPEN_EDIT.get()) is not None:
            async with self._scheduler.run(label.lower(), requires={self._store, *requires}):
                yield joined
            return
        edit = self.StateEdit(self._store)
        token = _OPEN_EDIT.set(edit)
        try:
            async with self._scheduler.run(label.lower(), requires={self._store, *requires}):
                try:
                    yield edit
                except BaseException:
                    if edit.before:
                        await self._store.update(edit.before)
                    raise
            await self._history.record(
                label, Change(before=edit.before, after=edit.after), self._store.update, merge_key=edit_id
            )
        finally:
            _OPEN_EDIT.reset(token)

    async def _load_profile_timelines(
        self, profile: Profile, start: Callable[[DeviceId], OwnClock | InputEdges] = lambda _generator: OwnClock()
    ) -> dict[DeviceId, Cycle]:
        """Load each generator of ``profile`` with its timeline's cycle, which starts as ``start`` gives for that
        generator: by default on its own clock, playing until stopped. Give back the cycles."""
        hal = self._hal
        cycles = {g: self._generator_cycle(g, timeline, start(g)) for g, timeline in profile.timelines.items()}
        await gather_all(*(hal.signal_generator(g).load(cycle) for g, cycle in cycles.items()), message="timelines")
        return cycles

    async def _load_timeline(self, generator: DeviceId, timeline: Timeline) -> None:
        """Load a timeline into a signal generator and save it into the active profile, then set what controls each
        laser and modulator. The profile's checks run first, so a timeline that does not fit is refused before the
        generator changes."""
        active = self._active_profile.value
        profile = self._store.value.profiles[active]
        candidate = profile.model_copy(update={"timelines": {**profile.timelines, generator: timeline}})
        if errors := candidate.problems(self._config).errors():
            errors = errors.under("profiles", active)
            raise RejectedError(errors)
        await self._hal.signal_generator(generator).load(self._generator_cycle(generator, timeline, OwnClock()))
        await self._store.update({("profiles", active, "timelines", generator): timeline})
        await self._apply_light(candidate)

    def _generator_cycle(self, generator: DeviceId, timeline: Timeline, start: OwnClock | InputEdges) -> Cycle:
        """``timeline`` as the cycle that ``generator`` plays: each wire's volts on that wire's pin. Raise
        :class:`RejectedError` when the timeline has problems with the generator's wires."""
        wires = self._config.wiring.outputs(generator)
        rendered = render(timeline, wires)
        if errors := rendered.problems.errors():
            raise RejectedError(errors)
        volts = {wires[name].pin: samples.volts.tolist() for name, samples in rendered.wires.items()}
        return Cycle(sample_rate=timeline.sample_rate, volts=volts, start=start)

    async def _move_axis(self, device: DeviceId, position: AxisPosition) -> None:
        """Move 1 device to a position, and wait until it is there: a name for a discrete axis, a number for a
        continuous one."""
        match self._hal.device(device), position:
            case DiscreteAxisHandle() as axis, str():
                await axis.move_to(position, wait=True)
            case ContinuousAxisHandle() as axis, float():
                await axis.move_to(position, wait=True)
            case _:
                raise RejectedError(f"'{device}' cannot go to {position!r}.")

    # === Operations ===

    @property
    def interface(self) -> InstrumentInterface:
        """Everything a client can ask this instrument, and the JSON Schema of its view."""
        kind = type(self)
        return InstrumentInterface(
            id=self._id,
            kind=f"{kind.__module__}.{kind.__qualname__}",
            operations=dict(self.operations),
            view=self.view_cls.model_json_schema(),
        )

    async def execute(self, operation: str, args: Mapping[str, Any]) -> Any:
        """Run an operation by name with ``args``, checked against its declaration first. Raise
        :class:`NotFoundError` for an operation the instrument does not have, and :class:`RejectedError` for arguments
        that do not fit."""
        bound = self._operations.get(operation)
        if bound is None:
            raise NotFoundError(f"No operation '{operation}'.")
        try:
            _, checked = bound.validate_params(**args)
        except OperationParamsError as error:
            raise RejectedError(str(error)) from None
        result = getattr(self, operation)(**checked)
        return await result if inspect.isawaitable(result) else result

    # === Helpers of this class ===

    async def _edit_power(self, mode: PowerMode, device: DeviceId, value: float) -> None:
        async with self._scheduler.run(f"setting {device} {mode} power to {value:g}", requires={self._store}):
            hal = self._hal
            ranges = await hal.light_power_ranges()
            if device not in ranges:
                raise RejectedError(f"'{device}' is not a laser or a modulator.")
            lowest, highest = ranges[device]
            if not math.isfinite(value):
                raise RejectedError(f"{value} is not a power.")
            power = Quantity.of(value, lowest.unit)
            active = self._active_profile.value
            before = self._store.value.profiles[active].power.get(device)
            position = None
            if before is not None and before.router is not None:
                position = (await hal.router_positions()).get(before.router)
                if position is None:
                    raise RejectedError(f"'{before.router}' is at no position now, so '{device}' has no power to set.")
            if before is not None:
                after = before.replace(mode, power, position)
            elif mode == "full":
                after = Power(full=power)
            else:
                raise RejectedError(f"'{device}' has no full power in this profile, so it has no dim power to set.")
            if errors := after.problems(lowest, highest).errors().under("profiles", active, "power", device):
                raise RejectedError(errors)
            await self._store.update({("profiles", active, "power", device): after.model_dump(mode="json")})
            in_use = self._power_mode.value
            now = after.at(in_use, position)
            if now is not None and (before is None or now != before.at(in_use, position)):
                await hal.set_light_powers({device: now.number})

    async def _apply_light(self, profile: Profile) -> None:
        """Set what controls each laser and modulator, as the profile's timelines say, then their powers."""
        await self._hal.set_light_control_modes(profile.live_inputs(self._config))
        await self._apply_powers(profile, self._power_mode.value)

    async def _apply_powers(self, profile: Profile, mode: PowerMode) -> None:
        """Set each power of the profile in a power mode, for the position each device that sends the light a
        different way is at now."""
        where = await self._hal.router_positions()
        numbers: dict[DeviceId, float] = {}
        for device, power in profile.power.items():
            position = where.get(power.router) if power.router is not None else None
            if (found := power.at(mode, position)) is not None:
                numbers[device] = found.number
        await self._hal.set_light_powers(numbers)

    def _profile_devices(self, profile: Profile) -> set[DeviceId]:
        """The devices that a profile uses: those on its light paths, and those it sets."""
        on_paths = profile.path_nodes(self._config) & set(self._config.all_devices)
        named = (profile.lights(), profile.positions, profile.props, profile.setup, profile.timelines)
        return on_paths.union(*named)

    async def _open_problems(self) -> Problems:
        """The problems that an open finds once the devices answer: none in the base. An instrument adds its own."""
        return Problems()

    def _settings_problems(self, state: InstrumentState) -> Problems:
        """The saved settings of ``state`` that their device cannot take, from what each device said it is when it
        opened: a property it does not have or cannot write, a setup command it does not have, and a position that is
        not 1 of its slots or not of its kind. Each is an error at its place, so it refuses a start, and
        :meth:`_apply_profile` leaves it out."""
        views = self._hal.device_views.value
        problems = self._saved_position_problems(state)
        for profile_id, profile in state.profiles.items():
            at = ("profiles", profile_id)
            for device, props in profile.props.items():
                if (view := views.get(device)) is None:
                    continue
                for name in props:
                    if (info := view.interface.props.get(name)) is None:
                        msg = f"'{device}' has no property '{name}'."
                        problems.add(ProfileIssueCode.PROFILE_PROPS_NO_SUCH_PROPERTY, msg, *at, "props", device, name)
                    elif info.access != "rw":
                        msg = f"'{device}' cannot set '{name}'."
                        problems.add(ProfileIssueCode.PROFILE_PROPS_READ_ONLY, msg, *at, "props", device, name)
            for device, commands in profile.setup.items():
                if (view := views.get(device)) is None:
                    continue
                for index, command in enumerate(commands):
                    if command.attr not in view.interface.operations:
                        msg = f"'{device}' has no command '{command.attr}'."
                        problems.add(ProfileIssueCode.PROFILE_SETUP_NO_SUCH_COMMAND, msg, *at, "setup", device, index)
        return problems

    def _saved_position_problems(self, state: InstrumentState) -> Problems:
        """The saved positions that their device cannot take: a name that
        is not 1 of a discrete axis's slots, or a position for a device that is not an axis of that kind."""
        wanted: list[tuple[KeyPath, DeviceId, AxisPosition]] = []
        for path, rules in state.position_rules():
            for device, rule in rules.items():
                names = rule.order if isinstance(rule, StageFollowRule) else [rule]
                wanted += [((*path, device), device, name) for name in names]
        views = self._hal.device_views.value
        problems = Problems()
        for loc, device, position in wanted:
            if device in self._config.all_devices and device not in views:
                continue  # not open: nothing to check against
            handle = self._hal.device(device) if device in views else None
            if isinstance(handle, DiscreteAxisHandle) and isinstance(position, str):
                labels = views[device].props["labels"].value
                if position not in labels.values():
                    known = ", ".join(sorted(str(label) for label in labels.values() if label))
                    msg = f"'{device}' has no slot '{position}' (it has {known})."
                    problems.add(ProfileIssueCode.POSITION_NO_SUCH_SLOT, msg, *loc)
            elif not (isinstance(handle, ContinuousAxisHandle) and isinstance(position, float)):
                if handle is None:
                    msg = f"'{device}' is not a device of this instrument."
                elif isinstance(position, str):
                    msg = f"'{device}' has no named slots, so it cannot go to '{position}'."
                elif isinstance(handle, DiscreteAxisHandle):
                    msg = f"'{device}' takes a slot name, not {position:g}."
                else:
                    msg = f"'{device}' is not an axis, so it cannot go to {position:g}."
                problems.add(ProfileIssueCode.POSITION_WRONG_KIND, msg, *loc)
        return problems

    def _schema(self) -> MetadataSchema:
        """The metadata type version of the state, read 1 time for each choice."""
        choice = self._store.value.metadata_schema
        if self._schema_read is None or self._schema_read[0] is not choice:
            self._schema_read = (choice, MetadataSchema(choice.body))
        return self._schema_read[1]

    def _metadata_problems(self) -> Problems:
        """A problem for each metadata value of a task that is empty but required, or does not fit the metadata
        type."""
        problems, schema = Problems(), self._schema()
        for index, task in enumerate(self._store.value.plan):
            for path, msg in schema.problems(task.metadata):
                problems.add(TaskIssueCode.TASK_METADATA_INVALID, f"{task.id}: {msg}", "plan", index, "metadata", *path)
        return problems

    def _fit_plan(self, schema: MetadataSchema) -> list[Task]:
        """The tasks of the plan, each with its metadata fitted to ``schema``: each value that fits it, and the
        schema's defaults for the rest."""
        plan: list[Task] = []
        for task in self._store.value.plan:
            metadata = schema.fitted(task.metadata)
            if problems := schema.draft_problems(metadata):
                raise RejectedError(f"{task.id} cannot use {schema.title}: {problems[0][1]}")
            plan.append(task.model_copy(update={"metadata": metadata}))
        return plan

    def _storage(self) -> StorageSpec:
        """Where the next run writes, with its store's address, which each camera's computer needs to reach it. Raise
        :class:`RejectedError` when the storage names a store without its address: a window gives the address when it
        chooses the store."""
        storage = self._store.value.storage
        if (remote := storage.remote) is not None and remote.address is None:
            msg = f"The store '{remote.store}' has no address here: choose the store again."
            raise RejectedError(msg, code=StorageIssueCode.STORAGE_UNKNOWN, loc=("storage",))
        return storage

    def _work_out_storage_target(self) -> StorageTarget | None:
        """What the write check needs: the storage with its store's address, and each camera that a profile of the
        plan uses. ``None`` when the storage names a store without its address."""
        state = self._store.value
        try:
            storage = self._storage()
        except RejectedError:
            return None
        cameras = {
            camera
            for task in state.plan
            for profile in task.profiles
            if profile in state.profiles
            for camera in state.profiles[profile].lights()
        }
        return storage, frozenset(cameras)

    async def _check_writes(self) -> WriteFailures:
        """Each camera of the storage target that cannot write to its storage, with the reason, and the target that
        was checked. A camera that is not open yet is left out."""
        target = self._storage_target.value
        if target is None:
            return target, {}
        storage, cameras = target
        handles = self._hal.area_cameras
        used = sorted(camera for camera in cameras if camera in handles)

        async def ask(
            camera: DeviceId,
        ) -> WriteFailure | None:  # the call starts inside: a check stopped first asks none
            try:
                return await asyncio.wait_for(handles[camera].check_writable(storage), _STORAGE_CHECK_WAIT_S)
            except TimeoutError:
                raise TimeoutError(f"{camera}'s computer did not answer in {_STORAGE_CHECK_WAIT_S:g} s") from None

        results = await asyncio.gather(*(ask(camera) for camera in used), return_exceptions=True)
        failures: dict[DeviceId, WriteFailure] = {}
        for camera, result in zip(used, results, strict=True):
            if isinstance(result, Exception):  # the camera's node could not be asked
                failures[camera] = WriteFailure(kind=WriteFailureKind.OTHER, cause=error_chain(result))
            elif isinstance(result, WriteFailure):
                failures[camera] = result
        return target, failures

    def _storage_problems(self) -> Problems:
        """A problem when the storage names a store without its address, else 1 for each camera that the last write
        check found unable to write to it. A check of an older storage target shows nothing."""
        problems = Problems()
        try:
            self._storage()
        except RejectedError as error:
            return error.problems
        checked, failures = self._write_failures.value
        if checked is None or checked != self._storage_target.value:
            return problems
        for camera, failure in failures.items():
            problems.append(
                Problem(
                    code=StorageIssueCode.STORAGE_NOT_WRITABLE,
                    msg=_write_failure_message(camera, checked[0], failure.kind),
                    loc=("storage", camera),
                    cause=failure.cause,
                )
            )
        return problems

    @staticmethod
    def _devices_resource_map(config: InstrumentConfig) -> dict[Resource, set[Resource]]:
        """Each device that other devices need, such as a hub, and every device that needs it, all the way down."""
        devices = config.all_devices
        needed_by: dict[str, set[str]] = {dev_id: set() for dev_id in devices}
        for device_id in devices:
            for dependency in dependencies(devices, device_id):
                needed_by[dependency].add(device_id)
        covers: dict[Resource, set[Resource]] = {}
        for device_id in devices:
            found: set[Resource] = set()
            pending = list(needed_by[device_id])
            while pending:
                if (other := pending.pop()) not in found:
                    found.add(other)
                    pending.extend(needed_by[other])
            if found:
                covers[device_id] = found
        return covers
