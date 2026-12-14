from typing import Self

import pytest
from pydantic import BaseModel, ValidationError, model_validator
from vxlib.issues import Issue, IssueCode, Level, Problem, Problems, RemoteError, describe_error, error_chain


class _Code(IssueCode):
    """Codes for these tests."""

    DUPLICATE_ID = "rig.duplicate_id", "Two devices share an ID."
    AXIS_MISSING = "stage.missing", "An axis is missing."
    AXIS_UNEXPECTED = "stage.unexpected", "An axis is not expected."
    RIG_X = "rig.x", "Something is wrong in the rig."
    PLAN_X = "plan.x", "Something is odd in the plan."
    KNOB_X = "knob.x", "A knob is loose."
    OLD = "old.thing", "A check that is no longer made.", True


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
                    where = ("nodes", node, device_id)
                    found.append(
                        Problem(code=_Code.DUPLICATE_ID, msg=msg, loc=where, detail=f"first on {seen[device_id]}")
                    )
                seen[device_id] = node
        found.raise_if_any(type(self).__name__)
        return self


class _Instrument(BaseModel, frozen=True):
    rig: _Rig


def test_a_validator_raises_every_problem_at_once_and_each_comes_back_with_its_code_place_and_detail():
    with pytest.raises(ValidationError) as caught:
        _Instrument.model_validate({"rig": {"nodes": {"a": ["x", "y"], "b": ["x", "y"]}}})

    found = Problems.from_validation(caught.value, "file")

    assert found == [
        Problem(
            code="rig.duplicate_id",
            msg="'x' is also on node 'a'",
            loc=("file", "rig", "nodes", "b", "x"),
            detail="first on a",
        ),
        Problem(
            code="rig.duplicate_id",
            msg="'y' is also on node 'a'",
            loc=("file", "rig", "nodes", "b", "y"),
            detail="first on a",
        ),
    ]


def test_a_plain_pydantic_error_is_named_validation_and_its_type():
    with pytest.raises(ValidationError) as caught:
        _Rig.model_validate({"nodes": 1})

    assert Problems.from_validation(caught.value, "rig") == [
        Problem(code="validation.dict_type", msg="Input should be a valid dictionary", loc=("rig", "nodes"))
    ]


def test_a_code_repeated_in_1_enum_fails_when_the_enum_is_defined() -> None:
    with pytest.raises(ValueError, match="duplicate values"):

        class _Twice(IssueCode):
            FIRST = "rig.x", "One."
            SECOND = "rig.x", "Two."


def test_an_issue_code_carries_its_code_and_explanation() -> None:
    assert _Code.DUPLICATE_ID == "rig.duplicate_id"
    assert f"{_Code.DUPLICATE_ID}" == "rig.duplicate_id"
    assert _Code.DUPLICATE_ID.explanation == "Two devices share an ID."
    assert not _Code.DUPLICATE_ID.retired
    assert _Code.OLD.retired
    assert Problem(code=_Code.RIG_X, msg="wrong").model_dump(mode="json")["code"] == "rig.x"


def test_under_puts_keys_in_front_of_each_place():
    found = Problems([Problem(code="a", msg="first", loc=("x",)), Problem(code="b", msg="second")])

    assert [problem.loc for problem in found.under("state", 0)] == [("state", 0, "x"), ("state", 0)]
    assert found.codes() == ["a", "b"]
    assert str(found) == "first second"


def test_assignments_names_each_missing_and_each_unexpected_key():
    found = Problems.assignments(
        expected={"x", "y"},
        assigned={"y", "z"},
        missing=_Code.AXIS_MISSING,
        unexpected=_Code.AXIS_UNEXPECTED,
        label="axis",
    )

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
    found.add(_Code.RIG_X, "Wrong.", level=Level.FATAL)
    found.add(_Code.PLAN_X, "Odd.")
    found.add(_Code.KNOB_X, "Loose.", level=Level.WARNING)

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


def _from[E: BaseException](error: E, cause: BaseException | None) -> E:
    """``error`` as ``raise error from cause`` leaves it."""
    error.__cause__ = cause
    return error


def _wrapped() -> ConnectionError:
    return _from(ConnectionError("no answer on COM3"), TimeoutError())


def test_the_chain_of_an_error_is_what_its_traceback_shows() -> None:
    handled = RuntimeError("cleanup failed")
    handled.__context__ = KeyError("x")  # what Python sets for a raise in an except, without from
    hidden = _from(RuntimeError("not found"), None)
    hidden.__context__ = KeyError("x")

    assert describe_error(_wrapped()) == "ConnectionError: no answer on COM3: TimeoutError"
    assert describe_error(handled) == "RuntimeError: cleanup failed: KeyError: 'x'"
    assert describe_error(hidden) == "RuntimeError: not found"


def test_a_remote_error_gives_the_chain_from_the_other_process() -> None:
    moved = _from(RuntimeError("laser-1 did not move"), RemoteError(error_chain(_wrapped())))

    assert (
        describe_error(moved) == "RuntimeError: laser-1 did not move: ConnectionError: no answer on COM3: TimeoutError"
    )


def test_a_cause_that_repeats_ends_the_chain() -> None:
    first, second = ValueError("a"), ValueError("b")
    first.__cause__, second.__cause__ = second, first

    assert describe_error(first) == "ValueError: a: ValueError: b"


def test_a_problem_keeps_its_cause_through_a_validation_error() -> None:
    msg = "Voxel cannot read device laser-1."
    problems = Problems([Problem.from_error(_wrapped(), code=_Code.RIG_X, msg=msg, loc=("laser-1",))])

    with pytest.raises(ValidationError) as caught:
        problems.raise_if_any("rig")

    assert Problems.from_validation(caught.value) == problems
