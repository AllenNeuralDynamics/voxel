"""The PI E-665 piezo axis against a fake PIPython GCS device that answers like the E-816."""

import sys
import types
from dataclasses import dataclass, field
from typing import Any

import pytest
from rigup.interface import describe_properties, operations_of
from vxl_drivers.axes.pi import DLL_NAME, PIE665Axis

AXIS = "A"


@dataclass
class _FakeGCS:
    """The E-816 as PIPython shows it: GCS queries return ``{axis: value}``. Positions are in µm; ``MOV`` sets the
    target and the stage reaches it only on :meth:`settle`."""

    dll: str = ""
    axes: list[str] = field(default_factory=lambda: [AXIS])
    usb: list[str] = field(default_factory=lambda: ["PI E-816 Computer Interface Module SN 111150532"])
    pos: float = 12.5
    target_um: float = 12.5
    svo: bool = False
    ont: bool = True
    ovf: bool = False
    vol: float = 31.0
    connected: bool = False
    calls: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)

    def EnumerateUSB(self) -> list[str]:  # noqa: N802
        return self.usb

    def ConnectUSB(self, serialnum: str) -> None:  # noqa: N802
        self.calls.append(("ConnectUSB", (serialnum,)))
        self.connected = True

    def ConnectRS232(self, comport: int, baudrate: int) -> None:  # noqa: N802
        self.calls.append(("ConnectRS232", (comport, baudrate)))
        self.connected = True

    def CloseConnection(self) -> None:  # noqa: N802
        self.calls.append(("CloseConnection", ()))
        self.connected = False

    def qIDN(self) -> str:  # noqa: N802
        return "PI-E816 V3.25\n"

    def read(self, command: str) -> str:
        assert command == f"SSN? {AXIS}"
        return "111150532\n"

    def qPOS(self, axis: str) -> dict[str, float]:  # noqa: N802
        return {axis: self.pos}

    def qMOV(self, axis: str) -> dict[str, float]:  # noqa: N802
        return {axis: self.target_um}

    def MOV(self, axis: str, value: float) -> None:  # noqa: N802
        self.calls.append(("MOV", (axis, value)))
        self.target_um = value
        self.ont = value == self.pos

    def qSVO(self, axis: str) -> dict[str, bool]:  # noqa: N802
        return {axis: self.svo}

    def SVO(self, axis: str, value: bool) -> None:  # noqa: N802
        self.calls.append(("SVO", (axis, value)))
        self.svo = value

    def qONT(self, axis: str) -> dict[str, bool]:  # noqa: N802
        return {axis: self.ont}

    def qOVF(self, axis: str) -> dict[str, bool]:  # noqa: N802
        return {axis: self.ovf}

    def qVOL(self, axis: str) -> dict[str, float]:  # noqa: N802
        return {axis: self.vol}

    def settle(self) -> None:
        self.pos = self.target_um
        self.ont = True

    def moves(self) -> list[float]:
        return [args[1] for name, args in self.calls if name == "MOV"]


@pytest.fixture
def gcs(monkeypatch: pytest.MonkeyPatch) -> _FakeGCS:
    """The fake controller, served by a fake ``pipython`` module whatever is installed."""
    fake = _FakeGCS()

    def gcs_device(dll: str) -> _FakeGCS:
        fake.dll = dll
        return fake

    module = types.ModuleType("pipython")
    module.__dict__["GCSDevice"] = gcs_device
    monkeypatch.setitem(sys.modules, "pipython", module)
    return fake


@pytest.fixture
def axis(gcs: _FakeGCS) -> PIE665Axis:
    del gcs
    return PIE665Axis("pi_z", travel_um=100.0)


def test_connects_over_usb_to_the_first_controller_and_enables_servo_without_a_jump(
    axis: PIE665Axis, gcs: _FakeGCS
) -> None:
    assert gcs.dll == DLL_NAME
    assert gcs.calls[0] == ("ConnectUSB", ("111150532",))
    assert gcs.calls[1:] == [("SVO", (AXIS, True)), ("MOV", (AXIS, 12.5))]
    assert (axis.idn, axis.serial_number) == ("PI-E816 V3.25", "111150532")
    assert axis.servo is True


def test_connects_over_rs232_and_leaves_servo_off(gcs: _FakeGCS) -> None:
    axis = PIE665Axis("pi_z", travel_um=100.0, com_port=3, baudrate=57600, enable_servo=False)
    assert gcs.calls == [("ConnectRS232", (3, 57600))]
    assert axis.servo is False


def test_a_missing_axis_closes_the_connection(gcs: _FakeGCS) -> None:
    with pytest.raises(ValueError, match="Axis 'B' not found"):
        PIE665Axis("pi_z", travel_um=100.0, axis="B")
    assert gcs.connected is False


def test_no_controller_on_usb_is_an_error(gcs: _FakeGCS) -> None:
    gcs.usb = []
    with pytest.raises(RuntimeError, match="No PI E-816/E-665 controller found on USB"):
        PIE665Axis("pi_z", travel_um=100.0)


def test_limits_default_to_the_travel_and_home_to_its_middle(axis: PIE665Axis) -> None:
    assert (axis.limits.low, axis.limits.high) == (0.0, 100.0)
    assert axis.home == 50.0


def test_limits_must_be_ordered(gcs: _FakeGCS) -> None:
    del gcs
    with pytest.raises(ValueError, match="must be below"):
        PIE665Axis("pi_z", travel_um=100.0, lower_limit=60.0, upper_limit=40.0)


def test_moves_are_mov_in_microns_inside_the_software_limits(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.move_to(40.0)
    assert gcs.moves()[-1] == 40.0
    with pytest.raises(ValueError, match="outside limits"):
        axis.move_to(100.5)
    axis.set_limits(10.0, 30.0)
    with pytest.raises(ValueError, match="outside limits"):
        axis.move_to(40.0)
    assert gcs.moves()[-1] == 40.0


def test_moves_need_the_servo(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.servo = False
    assert gcs.calls[-1] == ("SVO", (AXIS, False))
    with pytest.raises(RuntimeError, match="Servo is off"):
        axis.move_to(40.0)
    assert not axis.is_moving


def test_moving_until_on_target_and_within_tolerance(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.move_to(40.0)
    assert axis.is_moving
    gcs.ont = True  # the ONT flag alone can assert before the stage gets there
    assert axis.is_moving
    gcs.pos = 39.9
    assert not axis.is_moving
    assert axis.target == 40.0


def test_await_movement_waits_for_settled_samples_and_times_out(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.move_to(40.0)
    with pytest.raises(TimeoutError):
        axis.await_movement(timeout_s=0.02)
    gcs.settle()
    axis.await_movement(timeout_s=1.0)


def test_go_home_moves_to_the_home_position(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.home = 20.0
    axis.go_home()
    assert gcs.moves()[-1] == 20.0


def test_halt_retargets_to_the_measured_position(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.move_to(80.0)
    gcs.pos = 33.0
    axis.halt()
    assert gcs.moves()[-1] == 33.0


def test_halt_does_nothing_with_the_servo_off(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.servo = False
    before = list(gcs.calls)
    axis.halt()
    assert gcs.calls == before


def test_a_logical_offset_moves_positions_but_not_physical_limits_or_home(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    gcs.pos = 30.0
    axis.set_zero_here()
    assert axis.position == pytest.approx(0.0)
    assert (axis.limits.low, axis.limits.high) == (-30.0, 70.0)
    assert axis.home == 20.0
    axis.move_to(5.0)
    assert gcs.moves()[-1] == 35.0
    axis.set_logical_position(100.0)
    assert axis.position == pytest.approx(100.0)
    assert axis.target == pytest.approx(105.0)


def test_overflow_is_the_fault_and_streams_read_the_controller(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    assert axis.fault is None
    gcs.ovf = True
    assert axis.overflow is True
    assert axis.fault == "piezo output saturated (overflow)"
    assert axis.voltage == 31.0
    assert axis.on_target is True


def test_it_only_moves_to_positions(axis: PIE665Axis) -> None:
    assert axis.abilities == []
    assert axis.pins == []
    assert axis.scan_state == "idle"
    with pytest.raises(NotImplementedError):
        axis.arm_steps(1.0, 3, "ttl_in")


def test_speed_and_acceleration_are_nominal_and_cannot_be_set(axis: PIE665Axis) -> None:
    assert axis.speed == pytest.approx(100.0 / 0.03)
    axis._set_speed(5.0)  # the E-816 has no VEL: ignored with a warning
    axis._set_acceleration(5.0)
    assert axis.speed == pytest.approx(100.0 / 0.03)
    assert axis.step_time(1.0) == 0.03


def test_the_interface_describes(axis: PIE665Axis) -> None:
    properties = describe_properties(axis)
    assert {"position", "limits", "servo", "voltage", "overflow", "target", "on_target", "home"} <= set(properties)
    assert (properties["limits"].stream, properties["idn"].stream, properties["home"].access) == (None, None, "rw")
    assert {"go_home", "await_movement", "set_limits", "set_zero_here"} <= set(operations_of(PIE665Axis))


def test_dispose_closes_the_connection(axis: PIE665Axis, gcs: _FakeGCS) -> None:
    axis.dispose()
    assert gcs.connected is False
