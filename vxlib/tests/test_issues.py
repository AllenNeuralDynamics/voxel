from typing import Self

import pytest
from pydantic import BaseModel, ValidationError, model_validator
from vxlib.issues import Issue, Level, Problem, Problems


class _Rig(BaseModel, frozen=True):
    nodes: dict[str, list[str]]

    @model_validator(mode="after")
    def _check(self) -> Self:
        found = Problems()
        seen: dict[str, str] = {}
        for node, device_ids in self.nodes.items():
            for device_id in device_ids:
                if device_id in seen:
                    msg = f"'{device_id}' is also on node '{seen[device_id]}'"
                    found.add("duplicate_id", msg, "nodes", node, device_id, detail=f"first on {seen[device_id]}")
                seen[device_id] = node
        found.raise_if_any(type(self).__name__)
        return self


class _Instrument(BaseModel, frozen=True):
    rig: _Rig


def test_a_validator_raises_every_problem_at_once_and_each_comes_back_with_its_place_and_detail():
    with pytest.raises(ValidationError) as caught:
        _Instrument.model_validate({"rig": {"nodes": {"a": ["x", "y"], "b": ["x", "y"]}}})

    found = Problems.from_validation(caught.value, "file")

    assert found == [
        Problem(
            code="file.duplicate_id",
            msg="'x' is also on node 'a'",
            loc=("file", "rig", "nodes", "b", "x"),
            detail="first on a",
        ),
        Problem(
            code="file.duplicate_id",
            msg="'y' is also on node 'a'",
            loc=("file", "rig", "nodes", "b", "y"),
            detail="first on a",
        ),
    ]


def test_a_plain_pydantic_error_becomes_a_problem_with_no_detail():
    with pytest.raises(ValidationError) as caught:
        _Rig.model_validate({"nodes": 1})

    assert Problems.from_validation(caught.value, "rig") == [
        Problem(code="rig.dict_type", msg="Input should be a valid dictionary", loc=("rig", "nodes"))
    ]


def test_under_puts_keys_in_front_of_each_place():
    found = Problems([Problem(code="a", msg="first", loc=("x",)), Problem(code="b", msg="second")])

    assert [problem.loc for problem in found.under("state", 0)] == [("state", 0, "x"), ("state", 0)]
    assert found.codes() == ["a", "b"]
    assert str(found) == "first; second"


def test_assignments_names_each_missing_and_each_unexpected_key():
    found = Problems.assignments(expected={"x", "y"}, assigned={"y", "z"}, code="stage", label="axis")

    assert [(problem.code, problem.loc) for problem in found] == [
        ("stage.missing", ("x",)),
        ("stage.unexpected", ("z",)),
    ]


def test_a_problem_is_an_issue_that_is_an_error_unless_it_says_warning() -> None:
    problem = Problem(code="rig.x", msg="wrong", loc=("devices", "camera"))
    assert isinstance(problem, Issue)
    assert problem.level is Level.ERROR
    assert Problem.model_validate({"code": "rig.x", "msg": "odd", "level": "warning"}).level is Level.WARNING
    assert problem.model_dump(mode="json")["level"] == "error"


def test_levels_are_ordered_by_what_they_refuse_and_errors_keeps_the_fatal_ones_too() -> None:
    assert Level.WARNING < Level.ERROR < Level.FATAL
    found = Problems()
    found.add("rig.x", "Wrong.", level=Level.FATAL)
    found.add("plan.x", "Odd.")
    found.add("knob.x", "Loose.", level=Level.WARNING)

    assert found.errors().codes() == ["rig.x", "plan.x"]
    assert found.fatal().codes() == ["rig.x"]
    assert [problem.level for problem in found.as_fatal()] == [Level.FATAL, Level.FATAL, Level.WARNING]


def test_warnings_alone_raise_nothing_and_never_join_the_raised_errors() -> None:
    warnings = Problems([Problem(code="knob.no_signal", msg="no signal", level=Level.WARNING)])
    warnings.raise_if_any("Only warnings")

    mixed = Problems([*warnings, Problem(code="timeline.no_wires", msg="no wires", loc=("timelines", "ao"))])
    with pytest.raises(ValidationError) as caught:
        mixed.raise_if_any("Mixed")

    assert Problems.from_validation(caught.value).codes() == ["timeline.no_wires"]
