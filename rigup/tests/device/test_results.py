import warnings
from typing import NamedTuple

import pytest
from pydantic import TypeAdapter
from rigup.device import PropModel, PropResults, Result, Results
from vxlib.issues import RemoteError

BATCH_JSON = '{"results":{"0:update_roi":{"ok":true,"value":{"x":0,"y":0,"w":4000,"h":2048}}}}'


class Range(NamedTuple):
    low: float
    high: float


def test_a_rebuilt_batch_member_dumps_cleanly() -> None:
    extracted = Results.model_validate_json(BATCH_JSON).results["0:update_roi"]
    rebuilt = Result.model_validate(extracted.model_dump())

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        payload = TypeAdapter(Result).dump_json(rebuilt)

    assert b'"w":4000' in payload


def test_a_named_tuple_value_crosses_as_a_list() -> None:
    assert PropModel.from_value(Range(-5.0, 5.0)).value == [-5.0, 5.0]


def test_prop_results_with_limits_round_trip_through_json() -> None:
    results = PropResults(
        results={
            "level": Result.ok(PropModel(kind="float", value=25.5, options=[0.0, 25.5, 100.0])),
            "binning": Result.err(ValueError("binning cannot be 3")),
        }
    )

    restored = PropResults.model_validate_json(results.model_dump_json())

    assert restored == results


def test_a_device_error_crosses_as_its_chain_and_is_raised_again() -> None:
    error = ConnectionError("no answer on COM3")
    error.__cause__ = TimeoutError()  # as `raise ... from` leaves it

    restored = Result[int].model_validate_json(Result[int].err(error).model_dump_json())

    with pytest.raises(RemoteError) as raised:
        restored.unwrap()

    assert str(raised.value) == "ConnectionError: no answer on COM3: TimeoutError"
    assert raised.value.__notes__[0].startswith("On the device's side:\n")  # the traceback from there
