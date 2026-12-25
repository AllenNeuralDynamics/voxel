from typing import Any

import pytest
from pydantic import ValidationError
from vxl_spim.state import SPIMState
from vxl_spim.task import Region, SPIMTask

from .support import Example, load, sweep_x

_REGION = {
    "outline": {"kind": "convex_hull", "points": [{"x": 0, "y": 0}, {"x": 8000, "y": 500}, {"x": 7000, "y": 6000}]},
    "bounds": [0, 3000],
}


def _preset(config_data: dict[str, Any], *tasks: dict[str, Any]) -> SPIMState:
    default = load(config_data).default
    plan = [SPIMTask.complete(task, default.task) for task in tasks]
    return SPIMState.model_validate({**default.model_dump(mode="json"), "plan": plan})


def _codes(config_data: dict[str, Any], *tasks: dict[str, Any]) -> list[str]:
    """The problems of the rig and of the defaults with ``tasks`` as the plan."""
    return Example(load(config_data).config, _preset(config_data, *tasks)).problems().codes()


def test_the_example_rig_and_plan_have_no_problems(config_data: dict[str, Any]) -> None:
    task = {"id": "brain", "region": _REGION, "profiles": ["gfp"]}
    assert _codes(config_data, task) == []
    assert _codes(sweep_x(config_data), task) == []


@pytest.mark.parametrize("device", ["fw", "missing"])
def test_a_task_cannot_claim_a_profile_position_or_an_unconfigured_device(
    config_data: dict[str, Any], device: str
) -> None:
    task = {"id": "brain", "region": _REGION, "profiles": ["gfp"], "positions": {device: "RFP"}}
    problems = _preset(config_data, task).problems(load(config_data).config)
    assert [(p.code, p.loc) for p in problems] == [("task.position.unexpected", ("plan", 0, "positions", device))]


def test_task_follow_rules_must_use_a_tiled_axis(config_data: dict[str, Any]) -> None:
    default = config_data["default"]
    default["positions"] = default["profiles"]["gfp"].pop("positions")
    rule = {"axis": "z", "order": ["GFP", "RFP"], "at": [100]}
    task = {"id": "brain", "region": _REGION, "profiles": ["gfp"], "positions": {"fw": rule}}
    problems = _preset(config_data, task).problems(load(config_data).config)
    assert [(p.code, p.loc) for p in problems] == [
        ("positions.follows_scan_axis", ("plan", 0, "positions", "fw", "axis"))
    ]


@pytest.mark.parametrize(
    ("points", "across", "along"),
    [([{"x": 0, "y": 0}, {"x": 1, "y": 1}], ("x", "y"), "z"), ([{"z": 0, "x": 0}, {"z": 1, "x": 1}], ("x", "z"), "y")],
)
def test_a_region_names_its_own_axes(points: list[dict[str, float]], across: tuple[str, str], along: str) -> None:
    region = Region.model_validate({"outline": {"kind": "bounding_box", "points": points}, "bounds": [0, 1]})
    assert (region.across, region.along) == (across, along)


@pytest.mark.parametrize(
    ("outline", "match"),
    [
        ({"kind": "bounding_box", "points": [{"x": 0, "y": 0}, {"x": 1, "z": 1}]}, "the same 2 stage axes"),
        ({"kind": "bounding_box", "points": [{"x": 0, "y": 0, "z": 0}, {"x": 1, "y": 1, "z": 1}]}, "the same 2"),
        ({"kind": "explicit_points", "points": [{"x": 0, "y": 0}, {"x": 0, "y": 0}]}, "must be unique"),
    ],
)
def test_outline_rules(outline: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        Region.model_validate({"outline": outline, "bounds": [0, 1]})


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"overlap": {"x": "10 %"}}, "task.overlap.missing"),
        ({"overlap": {"x": "10 %", "y": "10 %", "z": "10 %"}}, "task.overlap.unexpected"),
        ({"path": {"scan": {"x": "forward"}, "tiles": {"kind": "nearest_neighbor"}}}, "task.path.scan.missing"),
        (
            {"path": {"scan": {"z": "forward"}, "tiles": {"kind": "grid", "axes": [{"x": "alternate"}]}}},
            "task.path.grid_axes",
        ),
        (
            {
                "path": {
                    "scan": {"z": "forward"},
                    "tiles": {"kind": "grid", "axes": [{"x": "forward"}, {"y": "alternate"}]},
                }
            },
            "task.path.slowest_alternate",
        ),
        ({"path": {"scan": {"z": "forward"}, "tiles": {"kind": "as_given"}}}, "task.path.as_given_needs_points"),
        ({"profiles": ["missing"]}, "task.profile_missing"),
    ],
)
def test_task_axes_must_match_the_instrument(config_data: dict[str, Any], change: dict[str, Any], code: str) -> None:
    assert code in _codes(config_data, {"id": "t", "region": _REGION, "profiles": ["gfp"], **change})


@pytest.mark.parametrize(("point", "untiled"), [({"x": 0, "y": 0}, True), ({"y": 0, "z": 0}, False)])
def test_explicit_points_must_name_the_tiled_axes(
    config_data: dict[str, Any], point: dict[str, float], untiled: bool
) -> None:
    sweep_x(config_data)
    config_data["default"]["task"]["path"]["tiles"] = {"kind": "as_given"}
    region = {"outline": {"kind": "explicit_points", "points": [point]}, "bounds": [0, 1]}
    codes = _codes(config_data, {"id": "points", "region": region, "profiles": ["gfp"]})
    assert ("task.region.explicit_points_untiled" in codes) is untiled


@pytest.mark.parametrize(("specimen", "outside"), [([-1000, 9000], False), ([0, 5000], True)])
def test_a_region_stays_inside_the_specimen_range(
    config_data: dict[str, Any], specimen: list[float], outside: bool
) -> None:
    config_data["stage"]["x"]["specimen"] = specimen
    codes = _codes(config_data, {"id": "brain", "region": _REGION, "profiles": ["gfp"]})
    assert ("task.region.outside_specimen" in codes) is outside
