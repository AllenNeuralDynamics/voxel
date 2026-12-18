"""Opening SeqSweep: the rig starts at XY home with Z parked, whatever the stages were doing when it was switched on."""

import asyncio
import logging
import threading
import time

import pytest
from rigup.device.handle import PropView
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

    async def open_then_close_the_rig() -> None:
        await seqsweep.open()
        # Close the HAL directly: SeqSweep.close() would park and home again and add moves to the recorded events.
        # A failed open closes the HAL itself, so only the successful path needs this.
        await seqsweep._hal.close()

    asyncio.run(open_then_close_the_rig())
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
    with pytest.raises(RuntimeError, match="not at home"):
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


def test_an_unreferenced_z_with_xy_away_is_refused_before_anything_moves(motion: list[str], aborts: list[str]):
    # TODO: this case will retract Z by a relative move once that works on the rig; until then it fails early.
    with pytest.raises(RuntimeError, match="not at home"):
        _open(z_init={"referenced": False})
    assert motion == []  # no retract, no XY home, no reference
    assert sorted(aborts) == ["xy", "z"]


def _position_logs(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("After ")]


@pytest.mark.usefixtures("motion")
def test_the_open_logs_where_z_and_xy_are_after_each_step(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(x=0.0, y=0.0)))
    caplog.set_level(logging.INFO, logger="seqsweep")
    _open(z_init={"referenced": False})  # XY at home: reference, park
    steps = [message.split(":")[0] for message in _position_logs(caplog)]
    assert steps == ["After referencing Z", "After parking Z"]
    assert "Z=" in _position_logs(caplog)[0]
    assert "um" in _position_logs(caplog)[0]
    assert "XY=(" in _position_logs(caplog)[0]


@pytest.mark.usefixtures("motion")
def test_a_referenced_open_logs_the_park_and_the_home(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="seqsweep")
    _open()
    steps = [message.split(":")[0] for message in _position_logs(caplog)]
    assert steps == ["After parking Z", "After homing XY"]


def test_a_position_that_cannot_be_read_is_logged_and_does_not_raise(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig()))
        await seqsweep._hal.open()
        try:

            async def no_answer(_self):
                raise RuntimeError("no answer")

            monkeypatch.setattr(PropView, "get", no_answer)
            await seqsweep._log_position("testing")  # a diagnostic must not stop the open
        finally:
            monkeypatch.undo()
            await seqsweep._hal.close()

    caplog.set_level(logging.INFO, logger="seqsweep")
    asyncio.run(run())
    assert any("could not read the position (no answer)" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("referenced", "xy", "expected"),
    [
        (True, (0.0, 0.0), "Start case: Z referenced, XY at home"),
        (True, (50.0, 20.0), "Start case: Z referenced, XY away from home"),
        (False, (0.0, 0.0), "Start case: Z not referenced, XY at home"),
        (False, (50.0, 20.0), "Start case: Z not referenced, XY away from home"),
    ],
)
def test_the_open_logs_which_start_case_it_is_in_before_it_moves(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    referenced: bool,
    xy: tuple[float, float],
    expected: str,
):
    position = {"x": xy[0], "y": xy[1]}
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(**position)))
    monkeypatch.setattr(SimulatedScanController, "go_home", lambda _self: position.update(x=0.0, y=0.0))
    caplog.set_level(logging.INFO, logger="seqsweep")
    if not referenced and xy != (0.0, 0.0):  # refused (Z cannot be retracted yet), but the case is logged first
        with pytest.raises(RuntimeError, match="not at home"):
            _open(z_init={"referenced": referenced})
    else:
        _open(z_init={"referenced": referenced})
    messages = [r.getMessage() for r in caplog.records]
    case = next(i for i, message in enumerate(messages) if message.startswith(expected))
    first_move = next((i for i, message in enumerate(messages) if message.startswith("After ")), len(messages))
    assert case < first_move  # logged before anything moves
    assert f"XY at ({xy[0]:.3f}, {xy[1]:.3f}) mm, home (0.000, 0.000) mm" in messages[case]


# ---- a failed start stops both stages, whatever fails and however the abort goes -----------------------------------


@pytest.fixture
def aborts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each abort the rig receives, in order."""
    calls: list[str] = []
    z_abort, xy_abort = SimulatedZStage.abort, SimulatedScanController.abort

    def recording_z(self: SimulatedZStage) -> None:
        calls.append("z")
        z_abort(self)

    def recording_xy(self: SimulatedScanController) -> None:
        calls.append("xy")
        xy_abort(self)

    monkeypatch.setattr(SimulatedZStage, "abort", recording_z)
    monkeypatch.setattr(SimulatedScanController, "abort", recording_xy)
    return calls


def test_both_stages_are_aborted_when_xy_is_still_moving_at_the_start(
    aborts: list[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(SimulatedScanController, "is_running", property(lambda _self: True))
    with pytest.raises(RuntimeError, match="still moving"):
        _open()
    assert sorted(aborts) == ["xy", "z"]


def test_both_stages_are_aborted_when_the_first_reference_query_fails(
    aborts: list[str], monkeypatch: pytest.MonkeyPatch
):
    def no_answer(_self: SimulatedZStage) -> bool:
        raise RuntimeError("no answer")

    monkeypatch.setattr(SimulatedZStage, "read_is_referenced", no_answer)
    with pytest.raises(RuntimeError, match="no answer"):
        _open()
    assert sorted(aborts) == ["xy", "z"]


def test_a_z_abort_that_fails_does_not_skip_xy_or_hide_the_start_failure(
    aborts: list[str], monkeypatch: pytest.MonkeyPatch
):
    def park_fails(_self: SimulatedZStage) -> None:
        raise RuntimeError("park failed")

    def abort_fails(_self: SimulatedZStage) -> None:
        aborts.append("z")
        raise RuntimeError("z abort failed")

    monkeypatch.setattr(SimulatedZStage, "park", park_fails)
    monkeypatch.setattr(SimulatedZStage, "abort", abort_fails)
    with pytest.raises(RuntimeError, match="park failed"):  # the start failure, not the abort failure
        _open()
    assert "xy" in aborts


def test_a_z_abort_that_hangs_does_not_block_the_xy_abort(monkeypatch: pytest.MonkeyPatch):
    release = threading.Event()
    xy_aborted_at: list[float] = []
    xy_abort = SimulatedScanController.abort

    def park_fails(_self: SimulatedZStage) -> None:
        raise RuntimeError("park failed")

    def abort_hangs(_self: SimulatedZStage) -> None:
        release.wait(2)

    def timed_xy_abort(self: SimulatedScanController) -> None:
        xy_aborted_at.append(time.monotonic())
        xy_abort(self)

    monkeypatch.setattr(SimulatedZStage, "park", park_fails)
    monkeypatch.setattr(SimulatedZStage, "abort", abort_hangs)
    monkeypatch.setattr(SimulatedScanController, "abort", timed_xy_abort)
    seqsweep = SeqSweep(make_config(make_rig(abort_timeout_s=0.2)))
    started = time.monotonic()
    try:
        with pytest.raises(RuntimeError, match="park failed"):  # the start failure survives the hung abort
            asyncio.run(seqsweep.open())
        assert xy_aborted_at
        assert xy_aborted_at[0] - started < 1.0  # XY was not held up by the hung Z abort
    finally:
        release.set()


# ---- a start step that never returns fails the open instead of hanging it -------------------------------------------


@pytest.mark.parametrize(
    ("device", "method", "reached"),
    [
        (SimulatedZStage, "park", ["xy"]),  # a device runs one call at a time: its abort waits behind the stuck call
        (SimulatedScanController, "go_home", ["z"]),
    ],
)
def test_a_start_step_that_hangs_fails_the_open_and_aborts_the_stages(
    aborts: list[str], monkeypatch: pytest.MonkeyPatch, device: type, method: str, reached: list[str]
):
    release = threading.Event()
    monkeypatch.setattr(SimulatedScanController, "position_mm", property(lambda _self: XYPosition(x=50.0, y=0.0)))
    monkeypatch.setattr(device, method, lambda _self: release.wait(3))  # the call never returns in time
    seqsweep = SeqSweep(make_config(make_rig(startup_timeout_s=0.3, abort_timeout_s=0.3)))
    try:
        with pytest.raises(TimeoutError, match=r"did not finish within 0.3 s"):
            asyncio.run(seqsweep.open())
        assert sorted(aborts) == reached
    finally:
        release.set()


def test_a_diagnostic_read_that_hangs_is_logged_and_does_not_fail_the_open(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig(abort_timeout_s=0.2)))  # reads are limited like the abort
        await seqsweep._hal.open()
        try:

            async def never_answers(_self):
                await asyncio.sleep(30)

            monkeypatch.setattr(PropView, "get", never_answers)
            started = time.monotonic()
            await seqsweep._log_start_case(referenced=True)
            await seqsweep._log_position("testing")
            assert time.monotonic() - started < 2.0
        finally:
            monkeypatch.undo()
            await seqsweep._hal.close()

    caplog.set_level(logging.INFO, logger="seqsweep")
    asyncio.run(run())
    messages = [r.getMessage() for r in caplog.records]
    assert any("Start case: could not read where XY is" in m for m in messages)
    assert any("After testing: could not read the position" in m for m in messages)
