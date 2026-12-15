"""The PI Z stage config: what the config must give, and the safe default for referencing."""

import pytest
from pydantic import ValidationError
from seqsweep.devices.z_stage.pi_model import PiZStageConfig

VALID = {"serial": "0424005247", "axis": "1", "controller": "C-414", "reference_velocity_mm_s": 0.5}


def test_a_valid_config_is_accepted():
    config = PiZStageConfig.model_validate(VALID)
    assert (config.serial, config.axis, config.controller) == ("0424005247", "1", "C-414")


def test_an_unreferenced_axis_is_refused_unless_the_config_allows_referencing():
    assert PiZStageConfig.model_validate(VALID).reference_on_open is False
    assert PiZStageConfig.model_validate({**VALID, "reference_on_open": True}).reference_on_open is True


@pytest.mark.parametrize("missing", ["serial", "axis", "controller", "reference_velocity_mm_s"])
def test_every_connection_setting_is_required(missing: str):
    settings = {key: value for key, value in VALID.items() if key != missing}
    with pytest.raises(ValidationError, match=missing):
        PiZStageConfig.model_validate(settings)


@pytest.mark.parametrize("field", ["serial", "axis", "controller"])
def test_a_connection_setting_must_not_be_empty(field: str):
    with pytest.raises(ValidationError, match=field):
        PiZStageConfig.model_validate({**VALID, field: ""})


def test_an_unknown_setting_is_refused():
    with pytest.raises(ValidationError, match="speed"):
        PiZStageConfig.model_validate({**VALID, "speed": 1.0})


def test_the_config_cannot_be_changed_after_it_is_built():
    config = PiZStageConfig.model_validate(VALID)
    with pytest.raises(ValidationError):
        config.axis = "2"  # type: ignore[misc]


def test_the_on_target_window_is_optional():
    config = PiZStageConfig.model_validate(VALID)
    assert config.reference_velocity_mm_s == 0.5
    assert config.on_target_window_mm is None
    assert PiZStageConfig.model_validate({**VALID, "on_target_window_mm": 0.0005}).on_target_window_mm == 0.0005


@pytest.mark.parametrize("field", ["reference_velocity_mm_s", "on_target_window_mm"])
@pytest.mark.parametrize("value", [0.0, -1.0, float("inf"), float("nan")])
def test_the_speed_and_window_must_be_positive_and_finite(field: str, value: float):
    with pytest.raises(ValidationError, match=field):
        PiZStageConfig.model_validate({**VALID, field: value})
