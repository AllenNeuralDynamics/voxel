from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError
from vxl_instruments.spim.config import SWEEP_MARGIN, Scan, SPIMConfig, TriggerChain
from vxl_instruments.spim.state import SPIMState

from .support import Example, codes, load, two_arms

type Change = Callable[[dict[str, Any]], Any]


def test_config_round_trips_through_json(config_data: dict[str, Any]) -> None:
    example = load(config_data)
    assert SPIMConfig.model_validate(example.config.model_dump(mode="json")) == example.config
    assert SPIMState.model_validate(example.default.model_dump(mode="json")) == example.default


def _follow(data: dict[str, Any], axis: str) -> None:
    two_arms(data)["default"]["positions"] = {"arm_switch": {"axis": axis, "order": ["left", "right"], "at": [0]}}


def _wires(data: dict[str, Any]) -> dict[str, Any]:
    return data["wiring"]["ao_main"]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda d: d["devices"].update(software={"target": "builtins.object"}), "rig.reserved_name"),
        (lambda d: d["scan"].update(pacer="ao_mian"), "rig.scan.pacer_missing"),
        (lambda d: _follow(d, "z"), "positions.follows_scan_axis"),
    ],
)
def test_spim_rig_problems(config_data: dict[str, Any], change: Change, code: str) -> None:
    change(config_data)
    assert code in codes(load(config_data))


@pytest.mark.parametrize(
    ("scan", "match"),
    [
        ({"axis": "z", "motion": "step", "pacer": "ao_main", "margin": "5 %"}, "a step has none"),
        ({"axis": "z", "motion": "sweep", "pacer": "software"}, "can pace a step, not a sweep"),
    ],
)
def test_scan_rules(scan: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        Scan.model_validate(scan)


def test_a_sweep_that_gives_no_margin_gets_the_default_and_a_step_gets_none() -> None:
    sweep = Scan.model_validate({"axis": "z", "motion": "sweep", "pacer": "z_axis"})
    step = Scan.model_validate({"axis": "z", "motion": "step", "pacer": "ao_main"})
    assert (str(sweep.margin), step.margin) == (SWEEP_MARGIN, None)


def _chain(example: Example) -> TriggerChain:
    gfp = example.default.profiles["gfp"]
    return gfp.trigger_chain(example.config)


def test_with_software_the_program_moves_the_axis(config_data: dict[str, Any]) -> None:
    config_data["scan"]["pacer"] = "software"
    del _wires(config_data)["z_step"]
    del config_data["default"]["profiles"]["gfp"]["timelines"]["ao_main"]["signals"]["z_step"]
    example = load(config_data)
    assert codes(example) == []

    chain = _chain(example)
    assert chain.starters == ("ao_main",)
    assert list(chain.waits) == ["camera"]
