"""The PI Z stage driver, checked against a fake of pipython's GCSDevice.

The fake answers like the real one (pipython 2.14): the getters (``qPOS``, ``qONT``, ``qSVO``, ``qFRF``) return
``{axis: value}`` and ``axes`` lists the controller's axes. PI works in mm and the driver in um, so every position is
converted. By default the fake is a controller that is switched on, referenced and idle.
"""

import logging
from types import SimpleNamespace
from typing import ClassVar

import pytest
from seqsweep.devices.z_stage.base import ZLimits
from seqsweep.devices.z_stage.pi import PiZStage

AXIS = "1"
INF = float("inf")
NAN = float("nan")


class FakeGCSDevice:
    """The pipython calls the driver makes.

    A move takes two polls of ``qONT`` before the stage is on target. A test sets ``axes``, ``servo_on``, ``referenced``
    and the other class attributes to start from another state.
    """

    axes: ClassVar[list[str]] = [AXIS]
    servo_on: ClassVar[bool] = True
    referenced: ClassVar[bool] = True
    reference_succeeds: ClassVar[bool] = True  # False: FRF leaves the axis unreferenced
    wait_times_out: ClassVar[bool] = False  # True: pitools.waitontarget gives up
    max_velocity_mm_s: ClassVar[float] = 10.0  # the controller clamps a faster VEL to this
    ignores_writes: ClassVar[bool] = False  # True: SPA is accepted but the controller keeps its old value

    def __init__(self, controller: str) -> None:
        self.controller = controller
        self.calls: list[tuple] = []
        self.position_mm = 7.0
        self.velocity_mm_s = self.max_velocity_mm_s  # the controller starts at its maximum
        self.command_level = 0
        # What the controller holds for the two parameters the driver writes; SPA replaces them.
        self.parameters: dict[int, float] = {0x07000900: 0.0001, 0x07030300: 0.2}
        self._polls_left = 0

    def ConnectUSB(self, serialnum: str) -> None:  # noqa: N802 (pipython's name)
        self.calls.append(("ConnectUSB", serialnum))

    def CloseConnection(self) -> None:  # noqa: N802
        self.calls.append(("CloseConnection",))

    def qSVO(self, axes: str) -> dict[str, bool]:  # noqa: N802
        return {axes: self.servo_on}

    def SVO(self, axes: str, values: bool) -> None:  # noqa: N802
        self.calls.append(("SVO", axes, values))
        self.servo_on = values

    def qFRF(self, axes: str) -> dict[str, bool]:  # noqa: N802
        return {axes: self.referenced}

    def FRF(self, axes: str) -> None:  # noqa: N802
        self.calls.append(("FRF", axes))
        self.referenced = self.reference_succeeds

    def CCL(self, level: int, password: str) -> None:  # noqa: N802
        self.calls.append(("CCL", level, password))
        if level >= 1 and password != "advanced":  # noqa: S105 (PI's published password for level 1)
            raise RuntimeError("wrong password for the command level")
        self.command_level = level

    def SPA(self, axes: str, params: int, values: float) -> None:  # noqa: N802
        self.calls.append(("SPA", axes, params, values))
        if self.command_level < 1:  # the C-414 protects its parameters
            raise RuntimeError("protected param: current command level (CCL) too low (60)")
        if not self.ignores_writes:
            self.parameters[params] = values

    def qSPA(self, axes: str, params: int) -> dict[str, dict[int, float]]:  # noqa: N802
        return {axes: {params: self.parameters[params]}}  # as pipython: {axis: {parameter: value}}

    def HLT(self, axes: str, *, noraise: bool = False) -> None:  # noqa: N802
        self.calls.append(("HLT", axes, noraise))

    def VEL(self, axes: dict[str, float]) -> None:  # noqa: N802
        self.calls.append(("VEL", axes))
        self.velocity_mm_s = min(next(iter(axes.values())), self.max_velocity_mm_s)

    def qVEL(self, axes: str) -> dict[str, float]:  # noqa: N802
        return {axes: self.velocity_mm_s}

    def MOV(self, axes: str, values: float) -> None:  # noqa: N802
        self.calls.append(("MOV", axes, values))
        self.position_mm = values
        self._polls_left = 2

    def MVR(self, axes: str, values: float) -> None:  # noqa: N802
        self.calls.append(("MVR", axes, values))
        self.position_mm += values
        self._polls_left = 2

    def qPOS(self, axes: str) -> dict[str, float]:  # noqa: N802
        return {axes: self.position_mm}  # keyed by the argument, as pipython does

    def qONT(self, axes: str) -> dict[str, bool]:  # noqa: N802
        if self._polls_left > 0:
            self._polls_left -= 1
            return {axes: False}
        return {axes: True}


@pytest.fixture
def devices(monkeypatch: pytest.MonkeyPatch) -> list[FakeGCSDevice]:
    """The fake devices the driver opened, in order; the driver gets the fake instead of the vendor library."""
    opened: list[FakeGCSDevice] = []

    def open_device(controller: str) -> FakeGCSDevice:
        opened.append(FakeGCSDevice(controller))
        return opened[-1]

    def wait_on_target(device: FakeGCSDevice, axes: str, timeout: float) -> None:
        device.calls.append(("waitontarget", axes, timeout))
        if device.wait_times_out:
            raise SystemError(f"waitontarget() timed out after {timeout:.1f} seconds")

    pi = SimpleNamespace(GCSDevice=open_device, pitools=SimpleNamespace(waitontarget=wait_on_target))
    monkeypatch.setattr(PiZStage, "_import_library", staticmethod(lambda: pi))
    return opened


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses the driver asked for; nothing really sleeps."""
    asked: list[float] = []
    monkeypatch.setattr("seqsweep.devices.z_stage.pi.time", SimpleNamespace(sleep=asked.append))
    return asked


def _stage(**overrides: object) -> PiZStage:
    settings = {
        "serial": "0424005247",
        "axis": AXIS,
        "controller": "C-414",
        "reference_velocity_mm_s": 0.5,
        "on_target_tolerance_mm": 0.0005,
        "limits_um": (3000.0, 7000.0),
        "park_um": 7000.0,
        "settle_s": 0.0,
        "motion_timeout_s": 60.0,
        "initial_velocity_mm_s": 1.0,
        **overrides,
    }
    return PiZStage("z", **settings)  # type: ignore[arg-type]


def _after_startup(device: FakeGCSDevice) -> list[tuple]:
    """The calls after the startup, whose last call is the first ``VEL`` (the configured speed)."""
    first_vel = next(i for i, call in enumerate(device.calls) if call[0] == "VEL")
    return device.calls[first_vel + 1 :]


def _moves(device: FakeGCSDevice) -> list[tuple]:
    return [call for call in _after_startup(device) if call[0] in {"VEL", "MOV", "MVR"}]


def _calls(device: FakeGCSDevice, name: str) -> list[tuple]:
    return [call for call in device.calls if call[0] == name]


def test_opening_connects_to_the_named_controller_by_serial_number(devices: list[FakeGCSDevice]):
    _stage()
    assert devices[0].controller == "C-414"
    assert ("ConnectUSB", "0424005247") in devices[0].calls


@pytest.mark.usefixtures("devices")
def test_the_stage_exposes_the_z_stage_settings():
    stage = _stage()
    assert stage.kind == "z_stage"
    assert stage.limits_um == ZLimits(min_um=3000.0, max_um=7000.0)
    assert stage.park_um == 7000.0


def test_a_bad_connection_setting_is_refused_before_connecting(devices: list[FakeGCSDevice]):
    with pytest.raises(ValueError, match="serial"):
        _stage(serial="")
    assert devices == []


def test_move_abs_sends_the_target_in_mm(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_abs(5000.0)
    assert _moves(devices[0]) == [("MOV", AXIS, 5.0)]  # no speed given: the stage keeps its current speed


def test_move_rel_sends_the_step_in_mm(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_rel(-1500.0)  # the stage starts parked at 7000 um, so this stays inside the limits
    assert _moves(devices[0]) == [("MVR", AXIS, -1.5)]


def test_move_rel_with_a_speed_sets_it_before_the_move(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_rel(-1000.0, velocity_mm_s=0.5)
    assert _moves(devices[0]) == [("VEL", {AXIS: 0.5}), ("MVR", AXIS, -1.0)]


def test_move_rel_is_allowed_while_the_axis_is_not_referenced(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "referenced", False)  # the position is unknown, so no limit can be checked
    stage = _stage()
    stage.move_rel(2000.0)
    assert _moves(devices[0]) == [("MVR", AXIS, 2.0)]


def test_move_rel_past_the_limits_is_refused_when_the_position_is_known(devices: list[FakeGCSDevice]):
    stage = _stage()  # parked at 7000 um, the far end of the travel
    with pytest.raises(ValueError, match="outside the limits"):
        stage.move_rel(1000.0)
    assert _moves(devices[0]) == []


@pytest.mark.parametrize("dz_um", [7000.1, -7000.1, INF, NAN])
def test_move_rel_longer_than_the_travel_or_not_a_number_is_refused(devices: list[FakeGCSDevice], dz_um: float):
    stage = _stage()
    with pytest.raises(ValueError, match="relative move"):
        stage.move_rel(dz_um)
    assert _moves(devices[0]) == []


def test_move_abs_with_a_speed_sets_it_before_the_move(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_abs(4250.0, velocity_mm_s=0.5)
    assert _moves(devices[0]) == [("VEL", {AXIS: 0.5}), ("MOV", AXIS, 4.25)]


@pytest.mark.parametrize("z_um", [2999.9, 7000.1, 0.0])
def test_move_abs_outside_the_limits_is_refused_before_the_stage_is_told(devices: list[FakeGCSDevice], z_um: float):
    stage = _stage()
    with pytest.raises(ValueError, match="outside the limits"):
        stage.move_abs(z_um)
    assert _moves(devices[0]) == []


@pytest.mark.parametrize("velocity", [0.0, -1.0, INF, NAN])
def test_move_abs_with_an_unusable_speed_is_refused_before_the_stage_is_told(
    devices: list[FakeGCSDevice], velocity: float
):
    stage = _stage()
    with pytest.raises(ValueError, match="velocity_mm_s must be positive"):
        stage.move_abs(5000.0, velocity_mm_s=velocity)
    assert _moves(devices[0]) == []


def test_every_call_uses_the_configured_axis_name(devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(FakeGCSDevice, "axes", ["Z"])
    stage = _stage(axis="Z")
    devices[0].position_mm = 4.25
    stage.move_abs(5000.0, velocity_mm_s=0.5)
    assert _moves(devices[0]) == [("VEL", {"Z": 0.5}), ("MOV", "Z", 5.0)]
    assert stage.position_um == 5000.0  # the reads are keyed by the same name


def test_position_is_read_from_the_stage_in_um(devices: list[FakeGCSDevice]):
    stage = _stage()
    devices[0].position_mm = 4.25
    assert stage.position_um == 4250.0


@pytest.mark.usefixtures("devices")
def test_the_stage_is_moving_until_it_is_on_target():
    stage = _stage()
    assert stage.read_is_moving() is False  # idle
    stage.move_abs(5000.0)
    assert [stage.read_is_moving(), stage.read_is_moving(), stage.read_is_moving()] == [True, True, False]


def test_park_moves_to_the_park_position(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_abs(4000.0)
    stage.park()
    assert _moves(devices[0])[-1] == ("MOV", AXIS, 7.0)


# -- startup: the axis, the servo and referencing ---------------------------------------------------------------------


def test_a_referenced_stage_with_the_servo_on_is_left_alone(devices: list[FakeGCSDevice]):
    _stage()
    assert _calls(devices[0], "SVO") == []
    assert _calls(devices[0], "FRF") == []
    assert _moves(devices[0]) == []  # nothing moves when the stage opens


def test_the_servo_is_switched_on_when_it_is_off_and_given_time_to_settle(
    devices: list[FakeGCSDevice], sleeps: list[float], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "servo_on", False)
    _stage()
    assert _calls(devices[0], "SVO") == [("SVO", AXIS, True)]
    assert sleeps == [0.5]  # as in the example script
    assert _moves(devices[0]) == []


@pytest.mark.usefixtures("devices")
def test_no_time_is_spent_settling_a_servo_that_is_already_on(sleeps: list[float]):
    _stage()
    assert sleeps == []


def test_an_unreferenced_axis_opens_and_nothing_moves(devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(FakeGCSDevice, "referenced", False)
    stage = _stage()
    assert stage.read_is_referenced() is False
    assert _calls(devices[0], "FRF") == []  # opening never moves the stage to its reference mark
    assert _moves(devices[0]) == []
    assert _calls(devices[0], "CloseConnection") == []


@pytest.mark.usefixtures("devices")
def test_a_referenced_axis_reports_it():
    assert _stage().read_is_referenced() is True


def test_a_move_is_refused_while_the_axis_is_not_referenced(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "referenced", False)
    stage = _stage()
    with pytest.raises(RuntimeError, match="not referenced"):
        stage.move_abs(5000.0)
    with pytest.raises(RuntimeError, match="not referenced"):
        stage.park()
    assert _moves(devices[0]) == []


def test_reference_sets_the_reference_speed_then_starts_the_move_and_returns_at_once(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "referenced", False)
    monkeypatch.setattr(FakeGCSDevice, "reference_succeeds", False)  # the move is still going when reference returns
    stage = _stage()
    stage.start_reference_move()
    calls = _after_startup(devices[0])
    assert calls == [
        ("CCL", 1, "advanced"),  # SPA needs command level 1; the level is raised only for the write
        ("SPA", AXIS, 0x07030300, 0.5),
        ("CCL", 0, ""),
        ("FRF", AXIS),
    ]  # no waiting here: the caller polls is_referenced
    assert stage.read_is_referenced() is False


def test_the_stage_is_referenced_once_the_reference_move_has_ended(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "referenced", False)
    stage = _stage()
    stage.start_reference_move()
    assert stage.read_is_referenced() is True
    stage.move_abs(5000.0)  # and moves are allowed again
    assert _moves(devices[0]) == [("MOV", AXIS, 5.0)]


ON_TARGET_OFF = pytest.mark.skip(
    reason="the on-target tolerance write at startup is commented out until checked on the rig (see the TODO in pi.py)"
)


@ON_TARGET_OFF
def test_the_on_target_tolerance_is_written_at_startup_with_the_level_raised_only_for_the_write(
    devices: list[FakeGCSDevice],
):
    _stage(on_target_tolerance_mm=0.0002)
    writes = [call for call in devices[0].calls if call[0] in {"CCL", "SPA"}]
    assert writes == [("CCL", 1, "advanced"), ("SPA", AXIS, 0x07000900, 0.0002), ("CCL", 0, "")]
    assert devices[0].command_level == 0  # not left raised


@ON_TARGET_OFF
def test_the_level_drops_again_when_the_write_fails(devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(FakeGCSDevice, "SPA", lambda *_args: (_ for _ in ()).throw(RuntimeError("write refused")))
    with pytest.raises(RuntimeError, match="write refused"):
        _stage()
    assert devices[0].calls[-2:] == [("CCL", 0, ""), ("CloseConnection",)]  # the level drops before the close


@ON_TARGET_OFF
def test_a_value_the_controller_did_not_take_is_an_error_and_closes_the_connection(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "ignores_writes", True)
    with pytest.raises(RuntimeError, match=r"did not take parameter 0x7000900"):
        _stage()
    assert _calls(devices[0], "CloseConnection") == [("CloseConnection",)]


def test_the_reference_move_does_not_start_when_the_speed_was_not_taken(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "referenced", False)
    stage = _stage()
    monkeypatch.setattr(devices[0], "ignores_writes", True)
    with pytest.raises(RuntimeError, match=r"did not take parameter 0x7030300"):
        stage.start_reference_move()
    assert _calls(devices[0], "FRF") == []  # the stage never runs at an unknown speed


@ON_TARGET_OFF
def test_a_wrong_password_stops_the_start_without_writing(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    def refuse(*_args: object) -> None:
        raise RuntimeError("wrong password for the command level")

    monkeypatch.setattr(FakeGCSDevice, "CCL", refuse)
    with pytest.raises(RuntimeError, match="wrong password"):
        _stage()
    assert _calls(devices[0], "SPA") == []


@pytest.mark.usefixtures("devices")
def test_the_vendor_library_does_not_log_every_command(monkeypatch: pytest.MonkeyPatch):
    vendor_logger = logging.getLogger("PIlogger")  # pipython logs each command and byte at DEBUG: 20 reads a second
    monkeypatch.setattr(vendor_logger, "level", logging.DEBUG)
    _stage()
    assert vendor_logger.level == logging.INFO


def test_an_axis_the_controller_does_not_have_is_refused(devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(FakeGCSDevice, "axes", ["X"])
    with pytest.raises(ValueError, match=r"axis '1' is not on the controller"):
        _stage()
    assert _calls(devices[0], "CloseConnection") == [("CloseConnection",)]


# -- abort and close --------------------------------------------------------------------------------------------------


def test_abort_halts_the_axis_and_ignores_the_stop_warning(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_abs(5000.0)
    stage.abort()
    # pipython raises "error 10, stopped by command" after a halt unless told not to: that is no failure here
    assert _calls(devices[0], "HLT") == [("HLT", AXIS, True)]


def test_abort_is_safe_when_idle(devices: list[FakeGCSDevice]):
    _stage().abort()
    assert _calls(devices[0], "HLT") == [("HLT", AXIS, True)]
    assert _moves(devices[0]) == []


def test_dispose_closes_the_connection_and_leaves_the_stage_where_it_is(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_abs(5000.0)
    before = len(devices[0].calls)
    stage.dispose()
    # the servo stays on and nothing moves or stops: closing must not change where the stage is
    assert devices[0].calls[before:] == [("CloseConnection",)]


def test_dispose_twice_closes_once(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.dispose()
    stage.dispose()
    assert _calls(devices[0], "CloseConnection") == [("CloseConnection",)]


def test_abort_after_dispose_does_nothing(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.dispose()
    stage.abort()  # the connection is closed: there is nothing to halt
    assert _calls(devices[0], "HLT") == []


def test_the_configured_speed_is_set_at_startup_and_read_back(devices: list[FakeGCSDevice]):
    stage = _stage(initial_velocity_mm_s=1.5)
    assert _calls(devices[0], "VEL") == [("VEL", {AXIS: 1.5})]
    assert stage.read_velocity() == 1.5  # asked of the controller


def test_a_speed_the_controller_did_not_accept_is_an_error_and_closes_the_connection(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(FakeGCSDevice, "max_velocity_mm_s", 0.8)  # clamps the configured 1.0
    with pytest.raises(RuntimeError, match="speed"):
        _stage(initial_velocity_mm_s=1.0)
    assert _calls(devices[0], "CloseConnection") == [("CloseConnection",)]


def test_set_velocity_changes_the_speed_for_later_moves(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.set_velocity(2.0)
    stage.move_abs(5000.0)
    assert _moves(devices[0]) == [("VEL", {AXIS: 2.0}), ("MOV", AXIS, 5.0)]
    assert stage.read_velocity() == 2.0


@pytest.mark.parametrize("velocity", [0.0, -1.0, INF, NAN])
def test_set_velocity_refuses_an_unusable_speed(devices: list[FakeGCSDevice], velocity: float):
    stage = _stage()
    with pytest.raises(ValueError, match="velocity_mm_s must be positive"):
        stage.set_velocity(velocity)
    assert [call for call in _after_startup(devices[0]) if call[0] == "VEL"] == []


def test_set_velocity_returns_the_speed_the_controller_took(
    devices: list[FakeGCSDevice], monkeypatch: pytest.MonkeyPatch
):
    stage = _stage()
    monkeypatch.setattr(devices[0], "max_velocity_mm_s", 3.0)  # the controller clamps a faster request
    assert stage.set_velocity(5.0) == 3.0
