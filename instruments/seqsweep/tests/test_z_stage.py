"""The Z stage contract, checked on the simulated stage: limits, parking, and the refusal of unsafe moves."""

import pytest
from seqsweep.devices.z_stage.base import ZLimits
from seqsweep.devices.z_stage.simulated import SimulatedZStage

LIMITS = (3000.0, 7000.0)  # safe minimum to travel maximum, in um; 0 is toward the sample
PARK = 7000.0
INF = float("inf")
NAN = float("nan")


def _stage(**overrides: object) -> SimulatedZStage:
    settings = {
        "limits_um": LIMITS,
        "park_um": PARK,
        "settle_s": 0.0,
        "motion_timeout_s": 60.0,
        "initial_velocity_mm_s": 1.0,
        **overrides,
    }
    return SimulatedZStage("z", **settings)  # type: ignore[arg-type]


def test_stage_reports_the_z_stage_kind():
    assert _stage().kind == "z_stage"


def test_stage_exposes_its_settings():
    stage = _stage(settle_s=0.2, motion_timeout_s=30.0)
    assert stage.limits_um == ZLimits(min_um=3000.0, max_um=7000.0)
    assert stage.park_um == PARK
    assert stage.settle_s == 0.2
    assert stage.motion_timeout_s == 30.0


# Starts parked and not moving
def test_stage_starts_parked_and_not_moving():
    stage = _stage()
    assert stage.position_um == PARK
    assert stage.read_is_moving() is False


def test_move_abs_goes_to_the_target():
    stage = _stage()
    stage.move_abs(5000.0)
    assert stage.position_um == 5000.0


@pytest.mark.parametrize("z_um", [2999.9, 7000.1, 0.0])
def test_move_abs_outside_the_limits_is_refused_and_stays_put(z_um: float):
    stage = _stage()
    stage.move_abs(5000.0)
    with pytest.raises(ValueError, match="outside the limits"):
        stage.move_abs(z_um)
    assert stage.position_um == 5000.0


@pytest.mark.parametrize("z_um", [3000.0, 7000.0])
def test_move_abs_accepts_the_limits_themselves(z_um: float):
    stage = _stage()
    stage.move_abs(z_um)
    assert stage.position_um == z_um


@pytest.mark.parametrize("velocity", [0.0, -1.0, INF, -INF, NAN])
def test_move_abs_refuses_a_speed_that_is_not_positive_and_finite(velocity: float):
    stage = _stage()
    with pytest.raises(ValueError, match="velocity_mm_s must be positive"):
        stage.move_abs(5000.0, velocity_mm_s=velocity)
    assert stage.position_um == PARK


def test_park_returns_to_the_park_position():
    stage = _stage()
    stage.move_abs(4000.0)
    stage.park()
    assert stage.position_um == PARK


def test_abort_is_safe_when_idle():
    stage = _stage()
    stage.abort()
    assert stage.position_um == PARK


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"limits_um": (7000.0, 3000.0)}, "limits_um must be"),
        ({"limits_um": (3000.0, 3000.0)}, "limits_um must be"),
        ({"park_um": 8000.0}, "outside limits_um"),
        ({"park_um": 2000.0}, "outside limits_um"),
        ({"settle_s": -0.1}, "settle_s must not be negative"),
        ({"motion_timeout_s": 0.0}, "motion_timeout_s must be positive"),
        ({"limits_um": (0.0, INF)}, "limits_um must be finite"),  # no upper limit would protect nothing
        ({"limits_um": (-INF, 7000.0)}, "limits_um must be finite"),
        ({"limits_um": (NAN, 7000.0)}, "limits_um must be finite"),
        ({"limits_um": (3000.0, NAN)}, "limits_um must be finite"),
        ({"settle_s": INF}, "settle_s must not be negative and must be finite"),
        ({"settle_s": NAN}, "settle_s must not be negative and must be finite"),
        ({"motion_timeout_s": INF}, "motion_timeout_s must be positive and finite"),
        ({"motion_timeout_s": -INF}, "motion_timeout_s must be positive and finite"),
        ({"motion_timeout_s": NAN}, "motion_timeout_s must be positive and finite"),  # a deadline that cannot expire
        ({"initial_velocity_mm_s": 0.0}, "velocity_mm_s must be positive"),
        ({"initial_velocity_mm_s": INF}, "velocity_mm_s must be positive and finite"),
        ({"initial_velocity_mm_s": NAN}, "velocity_mm_s must be positive and finite"),
    ],
)
def test_unusable_settings_are_refused_at_construction(overrides: dict[str, object], message: str):
    with pytest.raises(ValueError, match=message):
        _stage(**overrides)


@pytest.mark.parametrize("name", ["settle_s", "motion_timeout_s", "initial_velocity_mm_s"])
def test_settle_time_and_timeout_have_no_default(name: str):
    settings = {
        "limits_um": LIMITS,
        "park_um": PARK,
        "settle_s": 0.0,
        "motion_timeout_s": 60.0,
        "initial_velocity_mm_s": 1.0,
    }
    del settings[name]
    with pytest.raises(TypeError, match=name):
        SimulatedZStage("z", **settings)  # type: ignore[arg-type]


def test_the_stage_starts_at_the_configured_speed():
    assert _stage(initial_velocity_mm_s=0.7).read_velocity() == 0.7


def test_the_speed_can_be_changed_and_stays_until_changed_again():
    stage = _stage()
    stage.set_velocity(2.5)
    stage.move_abs(5000.0)  # no speed given: the current one
    assert stage.read_velocity() == 2.5


def test_a_move_with_a_speed_changes_the_current_speed():
    stage = _stage()
    stage.move_abs(5000.0, velocity_mm_s=0.4)
    assert stage.read_velocity() == 0.4


@pytest.mark.parametrize("velocity", [0.0, -1.0, INF, NAN])
def test_an_unusable_speed_is_refused_and_the_speed_stays(velocity: float):
    stage = _stage(initial_velocity_mm_s=1.0)
    with pytest.raises(ValueError, match="velocity_mm_s must be positive"):
        stage.set_velocity(velocity)
    assert stage.read_velocity() == 1.0


def test_the_stage_starts_referenced():
    assert _stage().read_is_referenced() is True


def test_an_unreferenced_stage_refuses_every_move_until_it_is_referenced():
    stage = _stage(referenced=False)
    assert stage.read_is_referenced() is False
    with pytest.raises(RuntimeError, match="not referenced"):
        stage.move_abs(5000.0)
    with pytest.raises(RuntimeError, match="not referenced"):
        stage.park()
    stage.start_reference_move()
    assert stage.read_is_referenced() is True
    stage.move_abs(5000.0)
    assert stage.position_um == 5000.0


def test_set_velocity_returns_the_speed_the_stage_took():
    assert _stage().set_velocity(2.5) == 2.5


def test_move_rel_steps_from_the_current_position():
    stage = _stage()  # parked at 7000
    stage.move_rel(-1500.0)
    assert stage.position_um == 5500.0


def test_move_rel_is_allowed_while_unreferenced_because_the_position_is_unknown():
    stage = _stage(referenced=False)
    stage.move_rel(2000.0)  # no limit can be checked without a position
    assert stage.position_um == PARK + 2000.0


def test_move_rel_past_the_limits_is_refused_when_referenced():
    stage = _stage()
    with pytest.raises(ValueError, match="outside the limits"):
        stage.move_rel(1000.0)
    assert stage.position_um == PARK


@pytest.mark.parametrize("dz_um", [7000.1, -7000.1, INF, -INF, NAN])
def test_move_rel_longer_than_the_travel_or_not_a_number_is_refused(dz_um: float):
    stage = _stage()
    with pytest.raises(ValueError, match="relative move"):
        stage.move_rel(dz_um)
    assert stage.position_um == PARK
