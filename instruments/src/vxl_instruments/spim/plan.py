"""The plan of the tasks: what a screen shows before a run, and the volumes that a run follows."""

import hashlib
import itertools
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import TypeAdapter
from vxlib.schema import FrozenModel
from vxlib.vector import Span, Transform, Vec3D

from vxl.devices.axes.continuous.base import AxisResolution
from vxl.devices.base import DeviceId
from vxl.devices.camera import AreaROI, CameraSensor
from vxl.devices.camera.base import ImageSpec
from vxl.instrument.geometry import AxisRun, camera_frame
from vxl.instrument.state import ProfileId, StageFollowRule, TaskId
from vxl.optics import AxisPosition, SpecimenAxis

from .config import SPIMConfig, SPIMProfile
from .state import SPIMState
from .task import ExplicitPoints, Grid, Region, SPIMTask, TaskDefaults

type FootprintId = str
"""A footprint's id: 8 hex characters of the SHA-256 of its content. The same footprint always has the same id."""

type Stop = tuple[int, int, int]
"""1 stop: its index into the values of the 1st and the 2nd tiled axis, and the index of its zone."""

type _Setup = tuple[tuple[DeviceId, AxisPosition], ...]

_COUNT_TOLERANCE = 1e-9
_AREA_TOLERANCE = 1e-12
_FIT_TOLERANCE = 1e-9
_ZERO = Vec3D(z=0.0, y=0.0, x=0.0)


@dataclass(frozen=True)
class Volume:
    """1 profile at 1 tile: the unit that runs, saved as 1 dataset for each camera. The stage starts at ``start`` and
    moves by ``scan``; ``positions`` are set before the scan runs; ``transforms`` give where each camera's pixels
    land."""

    task: TaskId
    profile: ProfileId
    start: Vec3D
    scan: AxisRun
    positions: Mapping[DeviceId, AxisPosition]
    transforms: Mapping[DeviceId, Transform]


class Footprint(FrozenModel):
    """Where 1 camera's pixels land with the stage at 0, for 1 light path, region of interest and binning. Pixel row
    ``r``, column ``c`` has its center at ``origin_um + r * row_um + c * column_um``."""

    camera: DeviceId
    origin_um: Vec3D
    row_um: Vec3D
    column_um: Vec3D
    size_px: dict[Literal["rows", "columns"], int]

    @classmethod
    def of(cls, camera: DeviceId, frame: Transform) -> Self:
        """The footprint of 1 frame of ``camera``: an array of shape (1, rows, columns)."""
        _, rows, columns = frame.shape
        size: dict[Literal["rows", "columns"], int] = {"rows": rows, "columns": columns}
        return cls(camera=camera, origin_um=frame.origin, row_um=frame.steps[1], column_um=frame.steps[2], size_px=size)

    @property
    def id(self) -> FootprintId:
        """8 hex characters of the SHA-256 of this footprint as JSON with sorted keys."""
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()[:8]

    @property
    def frame(self) -> Transform:
        """1 frame of the camera, as an array of shape (1, rows, columns)."""
        shape = (1, self.size_px["rows"], self.size_px["columns"])
        return Transform(self.origin_um, (_ZERO, self.row_um, self.column_um), shape)


class Zone(FrozenModel):
    """A stretch of the stage where the devices that follow the stage hold 1 position each: those positions, and
    the footprint of each camera of each profile there."""

    devices: dict[DeviceId, AxisPosition]
    cameras: dict[ProfileId, dict[DeviceId, FootprintId]]


class PlannedScan(FrozenModel):
    """Where a forward run takes its first frame on the scan axis, and the frames of each profile's run and the
    spacing between them: the profile's spacing as the scan axis runs it. A backward run starts at its last frame."""

    start_um: float
    frames: dict[ProfileId, int]
    spacing_um: dict[ProfileId, float]


class PlannedTask(FrozenModel):
    """The plan of 1 task, as a screen draws it. ``overlap`` is each footprint's real overlap with the neighboring
    stops on each tiled axis, as a fraction; an axis with 1 value has none. ``axis_values_um`` holds the stage
    positions that the stops take on each tiled axis, in stage order. ``stops`` are in run order. The visits are the
    stops times the task's profiles, in the order of the task's ``iteration``."""

    scan: PlannedScan
    overlap: dict[FootprintId, dict[SpecimenAxis, float]]
    zones: list[Zone]
    axis_values_um: dict[SpecimenAxis, list[float]]
    stops: list[Stop]


class Unplanned(FrozenModel):
    """Why a task has no plan. The code is ``task.plan.sensor_missing`` while a camera of the task has not reported its
    sensor, ``task.plan.resolution_missing`` while a stage axis has not reported its resolution, and
    ``task.plan.failed`` for any other reason."""

    code: Literal["task.plan.sensor_missing", "task.plan.resolution_missing", "task.plan.failed"]
    msg: str


@dataclass(frozen=True)
class TaskPlans:
    """The plan of every task, from 1 state and the sensors that the cameras reported: the footprints that the plans
    name, each task's plan or the reason it has none, and the volumes of the planned tasks in the order they run."""

    footprints: dict[FootprintId, Footprint]
    tasks: dict[TaskId, PlannedTask | Unplanned]
    volumes: tuple[Volume, ...]

    @property
    def fingerprint(self) -> str | None:
        """12 hex characters of the SHA-256 of the volumes as JSON with sorted keys; ``None`` while a task has no
        plan. The same volumes always give the same fingerprint."""
        if any(isinstance(planned, Unplanned) for planned in self.tasks.values()):
            return None
        data = TypeAdapter(list[Volume]).dump_python(list(self.volumes), mode="json")
        text = json.dumps(data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()[:12]

    def images(self, profiles: Mapping[ProfileId, SPIMProfile]) -> dict[DeviceId, list[ImageSpec]]:
        """The images that each camera writes for the plan: 1 for each volume that it takes part in, in the pixel
        format of the volume's profile."""
        images: dict[DeviceId, list[ImageSpec]] = {}
        for volume in self.volumes:
            profile = profiles[volume.profile]
            for camera, transform in volume.transforms.items():
                spec = ImageSpec(transform=transform, pixel_format=profile.pixel_format(camera))
                images.setdefault(camera, []).append(spec)
        return images


class Planner:
    """Plans the tasks of a SPIM instrument from its config, its state, the sensors of its cameras and the resolution
    of each stage axis.

    Stops are spaced by the area that every camera of the task sees in every setup the task uses: each profile, at
    each position that a device which follows the stage takes at a stop. On the scan axis every camera's run reaches
    past both ends of the region. Each stop, first frame and spacing is one the stage axes really go: rounded to their
    resolution."""

    def __init__(
        self,
        config: SPIMConfig,
        state: SPIMState,
        sensors: Mapping[DeviceId, CameraSensor],
        resolutions: Mapping[SpecimenAxis, AxisResolution],
    ) -> None:
        self._config = config
        self._state = state
        self._sensors = sensors
        self._resolutions = resolutions
        self._fixed = {d: p for d, p in state.positions.items() if not isinstance(p, StageFollowRule)}

    def plan(self) -> TaskPlans:
        """Each task's plan, or the reason it has none. A task that fails to plan for any reason has none; the other
        tasks are planned all the same."""
        footprints: dict[FootprintId, Footprint] = {}
        tasks: dict[TaskId, PlannedTask | Unplanned] = {}
        volumes: list[Volume] = []
        stage = self._config.stage
        unreported = sorted(stage.device(axis) for axis in stage.axes() if axis not in self._resolutions)
        for task in self._state.plan:
            if unreported:
                msg = f"{', '.join(unreported)} {'has' if len(unreported) == 1 else 'have'} not reported a resolution."
                tasks[task.id] = Unplanned(code="task.plan.resolution_missing", msg=msg)
                continue
            cameras = {c for p in task.profiles for c in self._state.profiles[p].lights()}
            if missing := sorted(cameras - self._sensors.keys()):
                msg = f"{', '.join(missing)} {'has' if len(missing) == 1 else 'have'} not reported a sensor."
                tasks[task.id] = Unplanned(code="task.plan.sensor_missing", msg=msg)
                continue
            found: dict[FootprintId, Footprint] = {}
            try:
                planned = self._plan_task(task, found)
                task_volumes = self._volumes(task, planned, found)
            except Exception as error:
                tasks[task.id] = Unplanned(code="task.plan.failed", msg=str(error) or type(error).__name__)
                continue
            footprints.update(found)
            tasks[task.id] = planned
            volumes += task_volumes
        return TaskPlans(footprints, tasks, tuple(volumes))

    def tile(self, profiles: Sequence[ProfileId], picks: Mapping[str, AxisPosition]) -> dict[SpecimenAxis, Span]:
        """The area on each tiled axis that every camera of ``profiles`` sees with the devices at ``picks``, around
        the stage position. Raise ``ValueError`` when they share none."""
        frames = [self._light(self._state.profiles[p], picks)[1] for p in profiles]
        return self._shared((frame for f in frames for frame in f.values()), self._config.scan.tiled())

    def _plan_task(self, task: SPIMTask, footprints: dict[FootprintId, Footprint]) -> PlannedTask:
        """The plan of 1 task, with its footprints added to ``footprints``. The setups start as the one with the
        stage at the region's middle; a setup that a stop takes outside them joins, and the stops are spaced again,
        until every stop takes a setup that the spacing counted."""
        state, scan, region = self._state, self._config.scan, task.region
        followers = [d for d, r in state.positions.items() if isinstance(r, StageFollowRule)]
        middle: dict[SpecimenAxis, float] = {axis: region.extent(axis).middle for axis in ("z", "y", "x")}
        setups: set[_Setup] = {self._setup_at(followers, middle, {})}
        while True:
            seen = {setup: self._footprints(task, dict(setup)) for setup in setups}
            frames = [f for s in seen.values() for cameras in s.values() for f in cameras.values()]
            tile = self._shared((f.frame for f in frames), scan.tiled())
            reached = [b[scan.axis] for b in (f.frame.bounds() for f in frames)]
            span = Span(
                region.extent(scan.axis).low - max(r.high for r in reached),
                region.extent(scan.axis).high - min(r.low for r in reached),
            )
            stages = self._tile_positions(region, task, tile)
            taken: list[_Setup] = []
            previous: Mapping[DeviceId, AxisPosition] = {}
            for stage in stages:
                setup = self._setup_at(followers, {**stage, scan.axis: span.middle}, previous)
                previous = dict(setup)
                taken.append(setup)
            if set(taken) <= setups:
                break
            setups |= set(taken)

        zone_of: dict[_Setup, int] = {}
        zones: list[Zone] = []
        for setup in taken:
            if setup not in zone_of:
                zone_of[setup] = len(zones)
                cameras = {p: {c: f.id for c, f in cs.items()} for p, cs in seen[setup].items()}
                zones.append(Zone(devices=dict(setup), cameras=cameras))
                footprints.update({f.id: f for cs in seen[setup].values() for f in cs.values()})
        tiled = scan.tiled()
        values: dict[SpecimenAxis, list[float]] = {axis: sorted({stage[axis] for stage in stages}) for axis in tiled}
        index = {axis: {value: i for i, value in enumerate(line)} for axis, line in values.items()}
        stops: list[Stop] = [
            (index[tiled[0]][s[tiled[0]]], index[tiled[1]][s[tiled[1]]], zone_of[setup])
            for s, setup in zip(stages, taken, strict=True)
        ]
        used = {f for z in zones for c in z.cameras.values() for f in c.values()}
        overlap = {f: self._overlap(footprints[f], values) for f in sorted(used)}
        spacings = {p: self._spacing(state.profiles[p]) for p in task.profiles}
        counts = {p: math.floor(span.length / spacing + _COUNT_TOLERANCE) + 1 for p, spacing in spacings.items()}
        start = self._resolutions[scan.axis].position(span.low)
        return PlannedTask(
            scan=PlannedScan(start_um=start, frames=counts, spacing_um=spacings),
            overlap=overlap,
            zones=zones,
            axis_values_um=values,
            stops=stops,
        )

    def _volumes(
        self, task: SPIMTask, planned: PlannedTask, footprints: Mapping[FootprintId, Footprint]
    ) -> list[Volume]:
        """The volumes that a run of ``task`` follows, in the order they run. With ``alternate`` on the scan axis,
        every 2nd stop runs from the far end back, over the same frame positions; both orders pass each stop's place
        on the tile path, so a stop's direction is the same for every profile."""
        scan, tiled = self._config.scan, self._config.scan.tiled()
        alternate = task.path.scan.get(scan.axis) == "alternate"

        def volume(number: int, stop: Stop, profile_id: ProfileId) -> Volume:
            profile = self._state.profiles[profile_id]
            zone = planned.zones[stop[2]]
            count, spacing = planned.scan.frames[profile_id], planned.scan.spacing_um[profile_id]
            backward = alternate and number % 2 == 1
            first = planned.scan.start_um
            if backward:
                first = self._resolutions[scan.axis].position(first + spacing * (count - 1))
                spacing = -spacing
            run = AxisRun(scan.axis, first, spacing, count, self._sweep_speed(profile, profile_id, abs(spacing)))
            at = {**{axis: planned.axis_values_um[axis][stop[i]] for i, axis in enumerate(tiled)}, scan.axis: first}
            start = Vec3D(z=at["z"], y=at["y"], x=at["x"])
            frames = {camera: footprints[f].frame for camera, f in zone.cameras[profile_id].items()}
            transforms = {camera: run.transform(frame, start) for camera, frame in frames.items()}
            positions = self._positions(profile, {**self._fixed, **zone.devices})
            return Volume(task.id, profile_id, start, run, positions, transforms)

        if task.iteration == "position_major":
            return [volume(i, stop, p) for i, stop in enumerate(planned.stops) for p in task.profiles]
        return [volume(i, stop, p) for p in task.profiles for i, stop in enumerate(planned.stops)]

    def _setup_at(
        self,
        followers: Sequence[DeviceId],
        stage: Mapping[SpecimenAxis, float],
        previous: Mapping[DeviceId, AxisPosition],
    ) -> _Setup:
        """The position of each device that follows the stage, with the stage at ``stage``."""
        at = self._state.positions_at(stage, previous)
        return tuple((d, at[d]) for d in followers)

    def _footprints(
        self, task: SPIMTask, followers: Mapping[DeviceId, AxisPosition]
    ) -> dict[ProfileId, dict[DeviceId, Footprint]]:
        """Each camera's footprint for each profile of ``task``, with the devices that follow the stage at
        ``followers``."""
        picks = {**self._fixed, **followers}
        found: dict[ProfileId, dict[DeviceId, Footprint]] = {}
        for profile_id in task.profiles:
            _, frames = self._light(self._state.profiles[profile_id], picks)
            found[profile_id] = {camera: Footprint.of(camera, frame) for camera, frame in frames.items()}
        return found

    def _light(
        self, profile: SPIMProfile, picks: Mapping[str, AxisPosition]
    ) -> tuple[dict[DeviceId, AxisPosition], dict[DeviceId, Transform]]:
        """What 1 profile needs with the instrument's devices at ``picks``: the positions to set, and each camera's
        frame at stage position 0. Raise ``ValueError`` when a camera gets no light, has not reported its sensor, or
        the paths from the sample to it do not agree on 1 magnification."""
        positions = self._positions(profile, picks)
        chosen = {**picks, **profile.positions}
        frames: dict[DeviceId, Transform] = {}
        for camera in profile.lights():
            if (sensor := self._sensors.get(camera)) is None:
                raise ValueError(f"'{camera}' has not reported its sensor.")
            region = profile.fov.get(camera, AreaROI(x=0, y=0, w=sensor.size_px.x, h=sensor.size_px.y))
            axes = self._config.camera_axes(camera, chosen)
            frames[camera] = camera_frame(axes, sensor, region, binning=self._binning(profile.props.get(camera, {})))
        return positions, frames

    def _positions(self, profile: SPIMProfile, picks: Mapping[str, AxisPosition]) -> dict[DeviceId, AxisPosition]:
        """The positions that 1 profile sets with the instrument's devices at ``picks``: those on its light paths.
        Raise ``ValueError`` when a camera gets no light."""
        chosen = {**picks, **profile.positions}
        optics = self._config.optics
        positions: dict[DeviceId, AxisPosition] = {}
        for camera, light in profile.lights().items():
            lit, seen = optics.paths_from(light, chosen), optics.paths_to(camera, chosen)
            if not lit or not seen:
                given = ", ".join(f"{node} at {value}" for node, value in chosen.items())
                given = given or "the devices at any position"
                raise ValueError(f"No light reaches '{camera}' with {given}.")
            on_paths = {node for path in (*lit, *seen) for node in path.nodes}
            positions.update({node: value for node, value in chosen.items() if node in on_paths})
        return positions

    def _spacing(self, profile: SPIMProfile) -> float:
        """The profile's spacing as the scan axis runs it: rounded to its resolution for what spaces the frames."""
        scan = self._config.scan
        return self._resolutions[scan.axis].spacing(profile.spacing, scan.spaced_by)

    def _sweep_speed(self, profile: SPIMProfile, profile_id: ProfileId, spacing: float) -> float | None:
        """The stage speed of a sweep, in µm/s: 1 ``spacing`` in each frame, slower by the scan's margin. The longest
        timeline of the profile sets the frame time, since each frame plays 1 cycle of every generator. A step has no
        speed."""
        scan = self._config.scan
        if scan.motion == "step":
            return None
        if not profile.timelines:
            raise ValueError(
                f"Profile '{profile_id}' has no timeline: a sweep takes its speed from the timeline's length."
            )
        frame_time = max(float(timeline.duration) for timeline in profile.timelines.values())
        return spacing / frame_time * (1 - float(scan.margin or 0))

    def _tile_positions(
        self, region: Region, task: TaskDefaults, tile: Mapping[SpecimenAxis, Span]
    ) -> list[dict[SpecimenAxis, float]]:
        """The stage position on each tiled axis of every stop, in the order they run. ``tile`` is what every camera
        sees around the stage position. Tiles overlap by the task's overlap, and the ones that miss the region are left
        out."""
        tiled = self._config.scan.tiled()
        outline = region.outline
        if isinstance(outline, ExplicitPoints):
            centers: list[dict[SpecimenAxis, float]] = [
                {axis: point[axis] for axis in tiled} for point in outline.points
            ]
        elif isinstance(task.path.tiles, Grid):
            lines: dict[SpecimenAxis, list[float]] = {
                axis: self._line(region.extent(axis), tile[axis].length, float(task.overlap[axis])) for axis in tiled
            }
            centers = self._grid(lines, task.path.tiles)
        else:
            raise NotImplementedError(f"tile order '{task.path.tiles.kind}' is not planned yet")
        positions: list[dict[SpecimenAxis, float]] = []
        for center in centers:
            stage: dict[SpecimenAxis, float] = {
                axis: self._resolutions[axis].position(center[axis] - tile[axis].middle) for axis in tiled
            }
            box: dict[SpecimenAxis, Span] = {
                axis: Span(stage[axis] + tile[axis].low, stage[axis] + tile[axis].high) for axis in tiled
            }
            if region.meets(box):
                positions.append(stage)
        return positions

    @staticmethod
    def _shared(frames: Iterable[Transform], axes: Sequence[SpecimenAxis]) -> dict[SpecimenAxis, Span]:
        """The span on each of ``axes`` that every frame sees. Raise ``ValueError`` when they share none."""
        bounds = [Planner._inside(frame, axes) for frame in frames]
        shared: dict[SpecimenAxis, Span] = {
            axis: Span(max(b[axis].low for b in bounds), min(b[axis].high for b in bounds)) for axis in axes
        }
        if empty := [axis for axis, span in shared.items() if span.length <= 0]:
            raise ValueError(f"The cameras of this task see no common area on {' and '.join(empty)}.")
        return shared

    @staticmethod
    def _inside(frame: Transform, axes: Sequence[SpecimenAxis]) -> dict[SpecimenAxis, Span]:
        """The largest box on the 2 tiled ``axes`` that ``frame`` images in full, around the middle of its shadow on
        them: the frame's bounds when its edges lie along the axes, and less when it is turned. Raise ``ValueError``
        when the shadow has no area."""
        a, b = axes
        _, rows, columns = frame.shape
        middle = frame.position((0, (rows - 1) / 2, (columns - 1) / 2))
        # The shadow is the middle plus s * u + t * v, with s and t from -1 to 1.
        u = (getattr(frame.steps[1], a) * rows / 2, getattr(frame.steps[1], b) * rows / 2)
        v = (getattr(frame.steps[2], a) * columns / 2, getattr(frame.steps[2], b) * columns / 2)
        area = abs(u[0] * v[1] - v[0] * u[1])
        if area < _AREA_TOLERANCE:
            raise ValueError(f"A camera frame sees no area on {a} and {b}.")
        # A box of half sizes (da, db) fits when p * da + q * db <= 1 and r * da + w * db <= 1.
        p, q, r, w = abs(v[1]) / area, abs(v[0]) / area, abs(u[1]) / area, abs(u[0]) / area
        candidates: list[tuple[float, float]] = []
        if p and q:
            candidates.append((1 / (2 * p), 1 / (2 * q)))
        if r and w:
            candidates.append((1 / (2 * r), 1 / (2 * w)))
        if determinant := p * w - q * r:
            candidates.append(((w - q) / determinant, (p - r) / determinant))
        fits = [
            (da, db)
            for da, db in candidates
            if da > 0 and db > 0 and p * da + q * db <= 1 + _FIT_TOLERANCE and r * da + w * db <= 1 + _FIT_TOLERANCE
        ]
        da, db = max(fits, key=lambda half: half[0] * half[1])
        return {
            a: Span(getattr(middle, a) - da, getattr(middle, a) + da),
            b: Span(getattr(middle, b) - db, getattr(middle, b) + db),
        }

    @staticmethod
    def _overlap(footprint: Footprint, values: Mapping[SpecimenAxis, list[float]]) -> dict[SpecimenAxis, float]:
        """How much of ``footprint`` the nearest neighboring stop sees again on each tiled axis, as a fraction. It is
        below 0 when there is a gap."""
        bounds = Planner._inside(footprint.frame, tuple(values))
        overlap: dict[SpecimenAxis, float] = {}
        for axis, line in values.items():
            if len(line) > 1:
                gap = min(b - a for a, b in itertools.pairwise(line))
                overlap[axis] = round(1 - gap / bounds[axis].length, 4)
        return overlap

    @staticmethod
    def _binning(props: Mapping[str, object]) -> int:
        value = props.get("binning", 1)
        if not isinstance(value, int):
            raise TypeError(f"binning must be a whole number, got {value!r}")
        return value

    @staticmethod
    def _line(extent: Span, length: float, overlap: float) -> list[float]:
        """The centers of tiles of ``length`` along 1 axis that overlap by ``overlap`` and cover ``extent``, centered
        on it."""
        step = length * (1 - overlap)
        count = max(1, math.ceil((extent.length - length) / step - _COUNT_TOLERANCE) + 1)
        first = extent.middle - step * (count - 1) / 2
        return [first + i * step for i in range(count)]

    @staticmethod
    def _grid(lines: Mapping[SpecimenAxis, list[float]], grid: Grid) -> list[dict[SpecimenAxis, float]]:
        """Every combination of the centers on each axis, fastest axis first, each axis from the end the grid starts it
        at. An ``alternate`` axis turns back each time a slower axis moves on."""
        paths = {axis: path for entry in grid.axes for axis, path in entry.items()}
        tiles: list[dict[SpecimenAxis, float]] = [{}]
        for axis in reversed(grid.axis_order):
            first = lines[axis][::-1] if grid.start.get(axis) == "high" else lines[axis]
            grown: list[dict[SpecimenAxis, float]] = []
            for index, tile in enumerate(tiles):
                values = first[::-1] if paths[axis] == "alternate" and index % 2 else first
                for value in values:
                    grown.append({**tile, axis: value})
            tiles = grown
        return tiles


__all__ = [
    "Footprint",
    "FootprintId",
    "PlannedScan",
    "PlannedTask",
    "Planner",
    "TaskPlans",
    "Unplanned",
    "Volume",
    "Zone",
]
