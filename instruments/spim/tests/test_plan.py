from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from vxl_spim.codes import SPIMIssueCode
from vxl_spim.plan import PlannedTask, Planner, Volume
from vxl_spim.task import SPIMTask
from vxlib.files import YamlDocument
from vxlib.issues import Problem
from vxlib.vector import IVec2D, Vec2D

from vxl.devices.axes.continuous.base import AxisResolution
from vxl.devices.camera import CameraSensor
from vxl.instrument.config import Stage
from vxl.instrument.geometry import AxisRun
from vxl.instrument.state import StageFollowRule
from vxl.optics import SpecimenAxis

from .support import TEMPLATES, Example, load, load_file

SLANT = 281.83
"""Half of what 1 open-top frame sees along X, in µm: its slanted sheet reaches about 565 µm along X."""


def _sensor(pixel: float, x: int, y: int) -> CameraSensor:
    return CameraSensor(pixel_um=Vec2D(x=pixel, y=pixel), size_px=IVec2D(x=x, y=y))


_ANY_DISTANCE = AxisResolution()


def _stage(resolution: AxisResolution) -> dict[SpecimenAxis, AxisResolution]:
    """``resolution`` on every stage axis."""
    return dict.fromkeys(Stage.axes(), resolution)


def _box(bounds: list[float], **axes: tuple[float, float]) -> dict[str, Any]:
    """A region: a box on 2 named axes, and ``bounds`` on the third."""
    (a, (a0, a1)), (b, (b0, b1)) = axes.items()
    return {"outline": {"kind": "bounding_box", "points": [{a: a0, b: b0}, {a: a1, b: b1}]}, "bounds": bounds}


def _plan(
    name: str, sensor: CameraSensor, region: dict[str, Any], profiles: tuple[str, ...] = ("gfp",), **task: Any
) -> list[Volume]:
    """The volumes of 1 task over ``region``, with ``profiles`` of a shipped template."""
    example = load_file(TEMPLATES / name)
    data = {"id": "t", "region": region, "profiles": list(profiles), **task}
    sensors = dict.fromkeys(example.config.optics.detectors(), sensor)
    state = example.default.model_copy(update={"plan": [SPIMTask.complete(data, example.default.task)]})
    plans = Planner(example.config, state, sensors, _stage(_ANY_DISTANCE)).plan()
    assert plans.fingerprint is not None, plans.tasks
    return list(plans.volumes)


def test_open_top_sweeps_x_one_slanted_frame_past_each_end() -> None:
    (volume,) = _plan("x-sweep-oblique.yaml", _sensor(6.5, 2048, 2048), _box([0, 500], x=(0, 1000), z=(0, 200)))
    run = volume.scan
    last = run.first + run.spacing * (run.count - 1)
    assert (run.axis, run.spacing) == ("x", 0.5)
    assert run.speed == pytest.approx(0.5 / 0.010 * 0.95)
    assert run.first == pytest.approx(-SLANT, abs=0.01)
    assert last == pytest.approx(1000 + SLANT, abs=run.spacing)
    assert volume.transforms["camera"].shape == (run.count, 2048, 2048)


def _stops(volumes: list[Volume], *axes: str) -> list[tuple[str, ...]]:
    """Each volume's profile and its stage start on ``axes``, rounded to whole µm."""
    return [(v.profile, *(str(round(getattr(v.start, axis))) for axis in axes)) for v in volumes]


_EXA = _sensor(3.76, 14192, 10640)
"""The exaSPIM camera: with the rig's optics, 1 frame sees about 8000 µm along X and 10700 µm along Y."""


def test_tiles_cover_the_region_with_overlap_and_snake_back_and_each_scans_z_from_the_low_end() -> None:
    volumes = _plan("z-step.yaml", _EXA, _box([0, 100], x=(0, 20000), y=(0, 15000)))
    # 3 tiles along X, 7200 µm apart (10 % overlap); 2 rows along Y; the X axis alternates, so row 2 runs back.
    assert _stops(volumes, "x", "y") == [
        ("gfp", "2799", "2697"),
        ("gfp", "10000", "2697"),
        ("gfp", "17201", "2697"),
        ("gfp", "17201", "12303"),
        ("gfp", "10000", "12303"),
        ("gfp", "2799", "12303"),
    ]
    assert {v.scan for v in volumes} == {AxisRun("z", 0.0, 1.0, 101)}


def test_a_grid_that_starts_at_the_high_corner_runs_from_there_and_snakes_back() -> None:
    tiles = {"kind": "grid", "axes": [{"x": "alternate"}, {"y": "forward"}], "start": {"x": "high", "y": "high"}}
    path = {"scan": {"z": "forward"}, "tiles": tiles}
    volumes = _plan("z-step.yaml", _EXA, _box([0, 100], x=(0, 20000), y=(0, 15000)), path=path)
    assert _stops(volumes, "x", "y") == [
        ("gfp", "17201", "12303"),
        ("gfp", "10000", "12303"),
        ("gfp", "2799", "12303"),
        ("gfp", "2799", "2697"),
        ("gfp", "10000", "2697"),
        ("gfp", "17201", "2697"),
    ]


def test_tiles_that_miss_the_region_are_left_out() -> None:
    triangle = {"kind": "convex_hull", "points": [{"x": 0, "y": 0}, {"x": 20000, "y": 0}, {"x": 0, "y": 15000}]}
    volumes = _plan("z-step.yaml", _EXA, {"outline": triangle, "bounds": [0, 100]})
    assert ("gfp", "17201", "12303") not in _stops(volumes, "x", "y")
    assert len(volumes) == 5


@pytest.mark.parametrize(
    ("outline", "stops"),
    [
        ({"kind": "bounding_box", "points": [{"x": 5000, "y": 5000}]}, [("5000", "5000")]),
        ({"kind": "convex_hull", "points": [{"x": 5000, "y": 5000}]}, [("5000", "5000")]),
        (
            {"kind": "convex_hull", "points": [{"x": 0, "y": 0}, {"x": 20000, "y": 15000}]},
            [("2799", "2697"), ("10000", "2697"), ("17201", "12303"), ("10000", "12303")],
        ),
    ],
)
def test_an_outline_that_is_a_point_or_a_line_gets_the_tiles_it_meets(
    outline: dict[str, Any], stops: list[tuple[str, str]]
) -> None:
    volumes = _plan("z-step.yaml", _EXA, {"outline": outline, "bounds": [0, 100]})
    assert [stop[1:] for stop in _stops(volumes, "x", "y")] == stops


def test_explicit_points_place_1_volume_on_each() -> None:
    points = {"kind": "explicit_points", "points": [{"x": 0, "y": 0}, {"x": 5000, "y": 9000}]}
    volumes = _plan("z-step.yaml", _EXA, {"outline": points, "bounds": [0, 100]})
    assert _stops(volumes, "x", "y") == [("gfp", "0", "0"), ("gfp", "5000", "9000")]


def test_a_region_drawn_from_the_side_tiles_y_and_z_and_every_stop_sweeps_the_same_x_back_and_forth() -> None:
    side = {"kind": "convex_hull", "points": [{"x": 0, "z": 0}, {"x": 3000, "z": 0}, {"x": 1500, "z": 1200}]}
    volumes = _plan("x-sweep-oblique.yaml", _sensor(6.5, 2048, 2048), {"outline": side, "bounds": [0, 1500]})
    assert _stops(volumes, "y", "z") == [
        ("gfp", "391", "121"),
        ("gfp", "1109", "121"),
        ("gfp", "1109", "600"),
        ("gfp", "391", "600"),
        ("gfp", "391", "1079"),
        ("gfp", "1109", "1079"),
    ]
    assert {_frames(v.scan) for v in volumes} == {_frames(volumes[0].scan)}  # the template's X alternates
    assert [v.scan.spacing > 0 for v in volumes] == [True, False, True, False, True, False]
    assert all(v.start.x == v.scan.first for v in volumes)


def _frames(run: AxisRun) -> tuple[float, ...]:
    """The frame positions a run covers, low to high, rounded to 0.01 µm."""
    return tuple(sorted(round(run.first + run.spacing * i, 2) for i in range(run.count)))


def test_profile_major_runs_every_stop_of_1_profile_before_the_next() -> None:
    region = _box([0, 1500], x=(0, 1000), z=(0, 200))
    volumes = _plan("x-sweep-oblique.yaml", _sensor(6.5, 2048, 2048), region, ("gfp", "cy5"), iteration="profile_major")
    assert [v.profile for v in volumes] == ["gfp", "gfp", "cy5", "cy5"]


def _edited(name: str, edit: Callable[[dict[str, Any]], None]) -> Example:
    """A shipped template after ``edit`` changes its file."""
    found = YamlDocument.read(TEMPLATES / name).data
    edit(found)
    return load({"id": "fx8k2m9q4r7t1v3w6y0z2b4c8d", **found["rig"], "default": found["default"]})


def _planner(
    example: Example,
    sensor: CameraSensor,
    tasks: dict[str, tuple[dict[str, Any], list[str]]],
    resolution: AxisResolution = _ANY_DISTANCE,
) -> Planner:
    """A planner for ``tasks``, each a region and its profiles, with every camera on ``sensor`` and every stage axis
    at ``resolution``."""
    plan = [
        SPIMTask.complete({"id": task_id, "region": region, "profiles": profiles}, example.default.task)
        for task_id, (region, profiles) in tasks.items()
    ]
    state = example.default.model_copy(update={"plan": plan})
    sensors = dict.fromkeys(example.config.optics.detectors(), sensor)
    return Planner(example.config, state, sensors, _stage(resolution))


def _zoom(data: dict[str, Any]) -> None:
    """A zoom changer of 1 or 2 times after the objective, that follows the stage along X: 1 times below 0 µm."""
    rig = data["rig"]
    rig["parts"]["zoom_1x"] = {"target": "vxl.parts.Objective", "magnification": 1.0}
    rig["parts"]["zoom_2x"] = {"target": "vxl.parts.Objective", "magnification": 2.0}
    rig["devices"]["zoom"] = {
        "target": "vxl.devices.axes.simulated.SimulatedDiscreteAxis",
        "init": {"slots": {"0": "zoom_1x", "1": "zoom_2x"}},
    }
    after = rig["optics"]["objective"]["to"]
    rig["optics"]["objective"] = {"to": "zoom"}
    rig["optics"]["zoom"] = {"to": after}
    data["default"]["positions"]["zoom"] = {"axis": "x", "order": ["zoom_1x", "zoom_2x"], "at": [0], "margin": 100}


def test_a_device_that_follows_the_stage_makes_zones_and_each_volume_takes_its_zones_position() -> None:
    planner = _planner(
        load_file(TEMPLATES / "z-step.yaml"), _EXA, {"t": (_box([0, 100], x=(0, 40000), y=(0, 9000)), ["gfp"])}
    )
    plans = planner.plan()
    planned = plans.tasks["t"]
    assert isinstance(planned, PlannedTask)
    (only,) = plans.footprints  # the side of the light does not move the picture
    assert len(only) == 8
    assert [zone.devices for zone in planned.zones] == [
        {"excitation_side_selector": "left"},
        {"excitation_side_selector": "right"},
    ]
    assert all(zone.cameras == {"gfp": {"camera": only}} for zone in planned.zones)
    xs = planned.axis_values_um["x"]
    assert [planned.zones[zone].devices["excitation_side_selector"] for _, _, zone in planned.stops] == [
        "left" if xs[i] < 20000 else "right" for i, _, _ in planned.stops
    ]
    volumes = list(plans.volumes)
    assert volumes[0].positions == {"excitation_side_selector": "left", "fw_emission": "BP525"}
    assert volumes[-1].positions == {"excitation_side_selector": "right", "fw_emission": "BP525"}
    assert volumes[0].transforms["camera"].shape == (101, 10640, 14192)


def test_a_zoom_that_follows_the_stage_spaces_the_stops_by_its_smaller_footprint() -> None:
    example = _edited("z-step.yaml", _zoom)
    planner = _planner(example, _EXA, {"t": (_box([0, 100], x=(-12000, 12000), y=(0, 9000)), ["gfp"])})
    plans = planner.plan()
    planned = plans.tasks["t"]
    assert isinstance(planned, PlannedTask)
    assert [zone.devices["zoom"] for zone in planned.zones] == ["zoom_1x", "zoom_2x"]
    wide, narrow = (zone.cameras["gfp"]["camera"] for zone in planned.zones)
    assert sorted(plans.footprints) == sorted({wide, narrow})
    assert planned.overlap[narrow]["x"] == pytest.approx(0.1)  # the task's overlap
    assert planned.overlap[wide]["x"] == pytest.approx(0.55)  # twice as wide: more overlap, no gap


def test_task_rules_replace_a_follower_and_keep_hysteresis_local_to_each_task() -> None:
    example = load_file(TEMPLATES / "z-step.yaml")
    device = "excitation_side_selector"
    points = [{"x": x, "y": 10000} for x in (23000, 24050, 24200, 23950)]
    region = {"outline": {"kind": "explicit_points", "points": points}, "bounds": [100, 200]}
    rule = StageFollowRule(axis="x", order=["left", "right"], at=[24000], margin=100)
    inherited = SPIMTask.complete({"id": "a", "region": region, "profiles": ["gfp"]}, example.default.task)
    fixed = inherited.model_copy(update={"id": "b", "positions": {device: "left"}})
    custom = inherited.model_copy(update={"id": "c", "positions": {device: rule}})
    # The first stop of the next task is inside the margin. It must start from the threshold alone.
    next_task = SPIMTask.complete(
        {
            "id": "d",
            "region": _box([100, 200], x=(23950, 23950), y=(10000, 10000)),
            "profiles": ["gfp"],
            "positions": {device: rule},
        },
        example.default.task,
    )
    state = example.default.model_copy(update={"plan": [inherited, fixed, custom, next_task]})
    plans = Planner(example.config, state, {"camera": _EXA}, _stage(_ANY_DISTANCE)).plan()
    assert plans.fingerprint is not None, plans.tasks
    for task, expected in {
        "a": ["right"] * 4,
        "b": ["left"] * 4,
        "c": ["left", "left", "right", "right"],
        "d": ["left"],
    }.items():
        planned = plans.tasks[task]
        assert isinstance(planned, PlannedTask)
        assert [planned.zones[z].devices[device] for _, _, z in planned.stops] == expected
        assert [v.positions[device] for v in plans.volumes if v.task == task] == expected
    assert all(v.positions["fw_emission"] == "BP525" for v in plans.volumes)


def test_a_task_can_make_a_fixed_zoom_follow_the_stage_and_change_tile_spacing() -> None:
    example = _edited("z-step.yaml", _zoom)
    default = example.default
    region = _box([0, 100], x=(-12000, 12000), y=(0, 9000))
    a = SPIMTask.complete({"id": "a", "region": region, "profiles": ["gfp"]}, default.task)
    b = a.model_copy(update={"id": "b", "positions": {"zoom": default.positions["zoom"]}})
    state = default.model_copy(update={"positions": default.positions | {"zoom": "zoom_1x"}, "plan": [a, b]})
    plans = Planner(example.config, state, {"camera": _EXA}, _stage(_ANY_DISTANCE)).plan()
    fixed, following = plans.tasks["a"], plans.tasks["b"]
    assert isinstance(fixed, PlannedTask)
    assert isinstance(following, PlannedTask)
    assert [zone.devices["zoom"] for zone in fixed.zones] == ["zoom_1x"]
    assert [zone.devices["zoom"] for zone in following.zones] == ["zoom_1x", "zoom_2x"]
    assert len(following.stops) > len(fixed.stops)
    assert {v.positions["zoom"] for v in plans.volumes if v.task == "a"} == {"zoom_1x"}
    assert {v.positions["zoom"] for v in plans.volumes if v.task == "b"} == {"zoom_1x", "zoom_2x"}
    wide, narrow = (zone.cameras["gfp"]["camera"] for zone in following.zones)
    assert fixed.overlap[wide]["x"] == pytest.approx(0.1)
    assert following.overlap[narrow]["x"] == pytest.approx(0.1)
    assert following.overlap[wide]["x"] == pytest.approx(0.55)


def test_cameras_of_1_profile_with_different_regions_space_the_stops_by_the_smallest() -> None:
    def shift(data: dict[str, Any]) -> None:
        data["default"]["profiles"]["round_1"]["fov"] = {"cam_4": {"x": 1000, "y": 600, "w": 2000, "h": 1000}}

    example = _edited("z-step-4-cameras.yaml", shift)
    region = _box([0, 10], x=(0, 20000), y=(0, 20000))
    plans = _planner(example, _sensor(6.5, 4096, 4096), {"t": (region, ["round_1"])}).plan()
    planned = plans.tasks["t"]
    assert isinstance(planned, PlannedTask)
    overlap = {plans.footprints[f].camera: value for f, value in planned.overlap.items()}
    assert sorted(overlap) == ["cam_1", "cam_2", "cam_3", "cam_4"]
    assert overlap["cam_4"] == pytest.approx({"x": 0.1, "y": 0.1})
    assert all(overlap[camera]["x"] > 0.1 for camera in ("cam_1", "cam_2", "cam_3"))


def test_each_stop_first_frame_and_spacing_is_one_the_stage_can_go() -> None:
    example = _edited("z-step.yaml", lambda data: data["default"]["profiles"]["gfp"].update(spacing=1.25))
    region = _box([0.03, 100], x=(0, 20000), y=(0, 15000))
    plans = _planner(example, _EXA, {"t": (region, ["gfp"])}, AxisResolution(move=0.1, steps=0.1)).plan()
    planned = plans.tasks["t"]
    assert isinstance(planned, PlannedTask)
    assert planned.scan.spacing_um == {"gfp": 1.2}
    assert {v.scan for v in plans.volumes} == {AxisRun("z", 0.0, 1.2, 84)}
    assert {v.transforms["camera"].steps[0].z for v in plans.volumes} == {1.2}
    assert all(value == round(value, 1) for v in plans.volumes for value in (v.start.x, v.start.y))


def test_reverse_start_uses_move_resolution_in_both_the_preview_and_the_capture() -> None:
    def alternate(data: dict[str, Any]) -> None:
        data["default"]["task"]["path"]["scan"]["z"] = "alternate"
        data["default"]["profiles"]["gfp"]["spacing"] = 1.2

    example = _edited("z-step.yaml", alternate)
    region = _box([0, 10], x=(0, 20000), y=(0, 15000))
    plans = _planner(example, _EXA, {"t": (region, ["gfp"])}, AxisResolution(move=1, steps=0.1)).plan()
    planned = plans.tasks["t"]
    assert isinstance(planned, PlannedTask)
    assert planned.scan.reverse_start_um["gfp"] == plans.volumes[1].scan.first == 10
    assert plans.volumes[1].scan.spacing == -1.2


def test_a_task_that_cannot_be_planned_holds_its_reason_and_the_others_are_planned() -> None:
    example = load_file(TEMPLATES / "z-step-4-cameras.yaml")
    region = _box([0, 10], x=(0, 1000), y=(0, 1000))
    sensors: dict[str, CameraSensor] = dict.fromkeys(("cam_1", "cam_2", "cam_3"), _sensor(6.5, 2048, 2048))
    plan = [
        SPIMTask.complete({"id": task_id, "region": region, "profiles": [profile]}, example.default.task)
        for task_id, profile in (("all", "round_1"), ("two", "round_3"))
    ]
    state = example.default.model_copy(update={"plan": plan})
    plans = Planner(example.config, state, sensors, _stage(_ANY_DISTANCE)).plan()
    assert plans.tasks["all"] == Problem(
        code=SPIMIssueCode.TASK_PLAN_SENSOR_MISSING, msg="cam_4 has not reported a sensor.", loc=("plan", 0)
    )
    assert isinstance(plans.tasks["two"], PlannedTask)
    assert sorted(f.camera for f in plans.footprints.values()) == ["cam_1", "cam_2"]
    assert {v.task for v in plans.volumes} == {"two"}
    assert plans.fingerprint is None


def test_any_failure_while_planning_a_task_leaves_it_unplanned() -> None:
    example = load_file(TEMPLATES / "z-step.yaml")
    gfp = example.default.profiles["gfp"]
    profile = gfp.model_copy(update={"props": {**gfp.props, "camera": {**gfp.props.get("camera", {}), "binning": 2.0}}})
    example = Example(example.config, example.default.model_copy(update={"profiles": {"gfp": profile}}))
    plans = _planner(example, _EXA, {"t": (_box([0, 100], x=(0, 20000), y=(0, 15000)), ["gfp"])}).plan()
    unplanned = plans.tasks["t"]
    assert isinstance(unplanned, Problem)
    assert (unplanned.code, unplanned.msg) == (SPIMIssueCode.TASK_PLAN_FAILED, "Voxel cannot plan task t.")
    assert unplanned.cause[-1].message == "binning must be a whole number, got 2.0"
    assert plans.fingerprint is None


def test_the_same_plan_gives_the_same_fingerprint_and_a_change_gives_another() -> None:
    example = load_file(TEMPLATES / "z-step.yaml")
    tasks = {"t": (_box([0, 100], x=(0, 20000), y=(0, 15000)), ["gfp"])}
    first = _planner(example, _EXA, tasks).plan().fingerprint
    assert _planner(example, _EXA, tasks).plan().fingerprint == first
    assert first is not None
    assert len(first) == 12
    smaller = _sensor(3.76, 14192, 10000)
    assert _planner(example, smaller, tasks).plan().fingerprint != first


def _turned(data: dict[str, Any]) -> None:
    """The camera turned 30° about its own axis."""
    data["rig"]["optics"]["camera"] = {"width": {"x": 0.5, "y": 0.8660254}, "height": {"x": -0.8660254, "y": 0.5}}


def _open_top(data: dict[str, Any]) -> None:
    """The frame slanted the other way, +X and -Z, as a view from below."""
    data["rig"]["optics"]["camera"] = {"width": {"y": 1}, "height": {"x": 1, "z": -1}}


def _dual_view(data: dict[str, Any]) -> None:
    """Cameras 1 and 3 slanted at +45° in X and Z, cameras 2 and 4 at -45°."""
    for camera, sign in (("cam_1", 1), ("cam_2", -1), ("cam_3", 1), ("cam_4", -1)):
        data["rig"]["optics"][camera] = {"width": {"y": 1}, "height": {"x": 1, "z": sign}}


def _times_imaged(volumes: list[Volume], camera: str, points: np.ndarray) -> np.ndarray:
    """How many volumes image each point with ``camera``, out to the outer edges of the first and last pixels. Each
    column of ``points`` is z, y, x, 1."""
    counts = np.zeros(points.shape[1])
    for volume in volumes:
        transform = volume.transforms[camera]
        index = np.linalg.solve(transform.matrix, points)[:3]
        shape = np.array(transform.shape, dtype=float)[:, None]
        counts += np.all((index >= -0.5) & (index <= shape - 0.5), axis=0)
    return counts


@pytest.mark.parametrize(
    ("name", "edit", "profile", "region"),
    [
        ("z-step.yaml", None, "gfp", _box([0, 100], x=(0, 6000), y=(0, 6000))),
        ("z-step.yaml", _turned, "gfp", _box([0, 100], x=(0, 6000), y=(0, 6000))),
        ("x-sweep-oblique.yaml", None, "gfp", _box([0, 600], y=(0, 2000), z=(0, 1200))),
        ("x-sweep-oblique.yaml", _open_top, "gfp", _box([0, 600], y=(0, 2000), z=(0, 1200))),
        ("z-step-4-cameras.yaml", _dual_view, "round_1", _box([0, 100], x=(0, 6000), y=(0, 6000))),
    ],
    ids=["square", "turned", "oblique", "open_top", "dual_view"],
)
def test_every_camera_of_the_profile_images_every_point_of_the_region(
    name: str, edit: Callable[[dict[str, Any]], None] | None, profile: str, region: dict[str, Any]
) -> None:
    example = _edited(name, edit) if edit else load_file(TEMPLATES / name)
    plans = _planner(example, _sensor(6.5, 2048, 2048), {"t": (region, [profile])}).plan()
    assert plans.fingerprint is not None, plans.tasks
    volumes = list(plans.volumes)
    planned = SPIMTask.complete({"id": "t", "region": region, "profiles": [profile]}, example.default.task)
    lines = []
    for axis in ("z", "y", "x"):
        extent = planned.region.extent(axis)
        lines.append(np.linspace(extent.low + 1e-3, extent.high - 1e-3, 15))
    grid = np.meshgrid(*lines, indexing="ij")
    points = np.stack([*(g.ravel() for g in grid), np.ones(grid[0].size)])
    for camera in volumes[0].transforms:
        missed = np.mean(_times_imaged(volumes, camera, points) == 0)
        assert missed == 0, f"{camera} never images {missed:.1%} of the region"
