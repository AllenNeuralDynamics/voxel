"""Opening SeqSweep: Z is referenced only with the XY stage at home, otherwise the rig refuses to open."""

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
    seqsweep = SeqSweep(make_config(make_rig(acs_init={"home_tolerance_mm": 0.01})))  # tighter than the offset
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
