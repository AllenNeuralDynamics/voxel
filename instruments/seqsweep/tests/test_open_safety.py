"""Opening SeqSweep: the rig starts at XY home with Z parked, whatever the stages were doing when it was switched on."""

import asyncio
import logging

import pytest
from seqsweep.devices.scan_controller.base import XYPosition
from seqsweep.devices.scan_controller.simulated import SimulatedScanController
from seqsweep.devices.z_stage.simulated import SimulatedZStage
from seqsweep.seqsweep import SeqSweep

from .support import make_config, make_rig


@pytest.fixture
def referenced(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each time a stage is told to reference; the real move is what the XY check protects."""
    calls: list[str] = []
    reference = SimulatedZStage.start_reference_move

    def recording(self: SimulatedZStage) -> None:
        calls.append("reference")
        reference(self)

    monkeypatch.setattr(SimulatedZStage, "start_reference_move", recording)
    return calls


def _open(z_init: dict | None = None) -> SeqSweep:
    seqsweep = SeqSweep(make_config(make_rig(z_init=z_init)))
    asyncio.run(seqsweep.open())
    return seqsweep


def test_an_unreferenced_z_is_referenced_when_xy_is_at_home(referenced: list[str]):
    _open(z_init={"referenced": False})
    assert referenced == ["reference"]


def test_a_referenced_z_is_left_alone(referenced: list[str]):
    _open()
    assert referenced == []


def test_the_rig_is_refused_when_xy_is_not_at_home_and_z_is_not_touched(
    referenced: list[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(x=50.0, y=0.0)))
    with pytest.raises(RuntimeError, match="not at home"):
        _open(z_init={"referenced": False})
    assert referenced == []


def test_a_small_offset_from_home_is_within_the_tolerance(referenced: list[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(x=0.05, y=-0.05)))
    _open(z_init={"referenced": False})  # the simulated controller's tolerance is 0.1 mm
    assert referenced == ["reference"]


def test_the_tolerance_is_the_one_of_the_xy_controller(referenced: list[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(x=0.05, y=0.0)))
    seqsweep = SeqSweep(
        make_config(make_rig(z_init={"referenced": False}, acs_init={"home_tolerance_mm": 0.01}))  # tighter than offset
    )
    with pytest.raises(RuntimeError, match=r"not at home.*tolerance 0\.01 mm"):
        asyncio.run(seqsweep.open())
    assert referenced == []


def test_a_z_that_does_not_end_up_referenced_fails_the_open(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedZStage, "start_reference_move", lambda _self: None)  # the reference move never ends
    seqsweep = SeqSweep(make_config(make_rig(z_init={"referenced": False, "motion_timeout_s": 0.2})))
    with pytest.raises(TimeoutError, match="not referenced"):
        asyncio.run(seqsweep.open())


def test_the_log_says_when_z_is_referenced(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="seqsweep")
    _open(z_init={"referenced": False})
    assert any(r.getMessage().startswith("Z referenced in ") for r in caplog.records)


def test_the_log_does_not_claim_a_reference_that_failed(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(SimulatedZStage, "start_reference_move", lambda _self: None)  # the reference move never ends
    caplog.set_level(logging.INFO, logger="seqsweep")
    seqsweep = SeqSweep(make_config(make_rig(z_init={"referenced": False, "motion_timeout_s": 0.2})))
    with pytest.raises(TimeoutError):
        asyncio.run(seqsweep.open())
    assert not any("Z referenced in" in r.getMessage() for r in caplog.records)


# ---- the start position: Z parked, XY home ----------------------------------------------------------------------


@pytest.fixture
def motion(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The order of the moves the open makes. XY starts away from home; go_home brings it back."""
    events: list[str] = []
    xy = {"x": 50.0, "y": 20.0}
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(**xy)))

    def go_home(_self: SimulatedScanController) -> None:
        events.append("xy home")
        xy.update(x=0.0, y=0.0)

    monkeypatch.setattr(SimulatedScanController, "go_home", go_home)
    park, reference = SimulatedZStage.park, SimulatedZStage.start_reference_move

    def recording_park(self: SimulatedZStage) -> None:
        events.append("z park")
        park(self)

    def recording_reference(self: SimulatedZStage) -> None:
        events.append("z reference")
        reference(self)

    monkeypatch.setattr(SimulatedZStage, "park", recording_park)
    monkeypatch.setattr(SimulatedZStage, "start_reference_move", recording_reference)
    return events


def test_a_referenced_z_is_parked_before_xy_goes_home(motion: list[str]):
    _open()  # Z referenced, XY away from home
    assert motion == ["z park", "xy home"]


def test_a_referenced_z_is_parked_and_xy_homed_even_when_xy_is_already_home(
    motion: list[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(x=0.0, y=0.0)))
    _open()  # the same two steps every time: no check whether XY needs them
    assert motion == ["z park", "xy home"]


def test_an_unreferenced_z_is_referenced_then_parked_when_xy_is_at_home(
    motion: list[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(x=0.0, y=0.0)))
    _open(z_init={"referenced": False})
    assert motion == ["z reference", "z park"]


def test_an_unreferenced_z_with_xy_away_from_home_still_refuses_to_open(motion: list[str]):
    # TODO (next step): retract Z with a relative move, home XY, then reference; until then the rig refuses.
    with pytest.raises(RuntimeError, match="not at home"):
        _open(z_init={"referenced": False})
    assert motion == []  # nothing moved
