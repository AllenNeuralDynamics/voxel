"""The PI Z stage driver, checked against a fake of pipython's GCSDevice.

The fake answers like the real one (pipython 2.14): ``qPOS`` and ``qONT`` return ``{axis: value}``. PI works in mm and
the driver in um, so every position is converted.
"""

from types import SimpleNamespace

import pytest
from seqsweep.devices.z_stage.base import ZLimits
from seqsweep.devices.z_stage.pi import PiZStage

AXIS = "1"
INF = float("inf")
NAN = float("nan")


class FakeGCSDevice:
    """The pipython calls the driver makes. A move takes two polls of ``qONT`` before the stage is on target."""

    def __init__(self, controller: str) -> None:
        self.controller = controller
        self.calls: list[tuple] = []
        self.position_mm = 7.0
        self._polls_left = 0

    def ConnectUSB(self, serialnum: str) -> None:  # noqa: N802 (pipython's name)
        self.calls.append(("ConnectUSB", serialnum))

    def VEL(self, axes: dict[str, float]) -> None:  # noqa: N802
        self.calls.append(("VEL", axes))

    def MOV(self, axes: str, values: float) -> None:  # noqa: N802
        self.calls.append(("MOV", axes, values))
        self.position_mm = values
        self._polls_left = 2

    def qPOS(self, axes: str) -> dict[str, float]:  # noqa: N802
        assert axes == AXIS  # the driver names its axis
        return {AXIS: self.position_mm}

    def qONT(self, axes: str) -> dict[str, bool]:  # noqa: N802
        assert axes == AXIS
        if self._polls_left > 0:
            self._polls_left -= 1
            return {AXIS: False}
        return {AXIS: True}


@pytest.fixture
def devices(monkeypatch: pytest.MonkeyPatch) -> list[FakeGCSDevice]:
    """The fake devices the driver opened, in order; the driver gets the fake instead of the vendor library."""
    opened: list[FakeGCSDevice] = []

    def open_device(controller: str) -> FakeGCSDevice:
        opened.append(FakeGCSDevice(controller))
        return opened[-1]

    monkeypatch.setattr(PiZStage, "_import_library", staticmethod(lambda: SimpleNamespace(GCSDevice=open_device)))
    return opened


def _stage(**overrides: object) -> PiZStage:
    settings = {
        "serial": "0424005247",
        "axis": AXIS,
        "controller": "C-414",
        "limits_um": (3000.0, 7000.0),
        "park_um": 7000.0,
        "settle_s": 0.0,
        "motion_timeout_s": 60.0,
        **overrides,
    }
    return PiZStage("z", **settings)  # type: ignore[arg-type]


def _moves(device: FakeGCSDevice) -> list[tuple]:
    return [call for call in device.calls if call[0] in {"VEL", "MOV"}]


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


def test_position_is_read_from_the_stage_in_um(devices: list[FakeGCSDevice]):
    stage = _stage()
    devices[0].position_mm = 4.25
    assert stage.position_um == 4250.0


@pytest.mark.usefixtures("devices")
def test_the_stage_is_moving_until_it_is_on_target():
    stage = _stage()
    assert stage.is_moving is False  # idle
    stage.move_abs(5000.0)
    assert [stage.is_moving, stage.is_moving, stage.is_moving] == [True, True, False]


def test_park_moves_to_the_park_position(devices: list[FakeGCSDevice]):
    stage = _stage()
    stage.move_abs(4000.0)
    stage.park()
    assert _moves(devices[0])[-1] == ("MOV", AXIS, 7.0)
