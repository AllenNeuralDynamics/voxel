"""The Thorlabs quadrant detector against a fake pylablib controller that fails on any call that is not a read."""

from types import SimpleNamespace
from typing import ClassVar

import pytest
from pylablib.devices.Thorlabs.kinesis import TQuadDetectorReadings
from vxl_drivers.quadrant_detectors import thorlabs
from vxl_drivers.quadrant_detectors.thorlabs import ThorlabsQuadrantDetector

from vxl.devices.quadrant_detector import QuadrantDetector


class _FakeKinesisQuadDetector:
    """Answers like a KPA101 and records each connection it opens."""

    model_no: ClassVar[str] = "KPA101"
    instances: ClassVar[list["_FakeKinesisQuadDetector"]] = []

    def __init__(self, conn: str, timeout: float = 3.0) -> None:
        self.conn = conn
        self.timeout = timeout
        self.closed = 0
        self.readings = TQuadDetectorReadings(xdiff=0.25, ydiff=-0.5, sum=4.0, xpos=0.0, ypos=0.0)
        _FakeKinesisQuadDetector.instances.append(self)

    def get_device_info(self) -> SimpleNamespace:
        return SimpleNamespace(serial_no=69254981, model_no=self.model_no, fw_ver="2.0.3")

    def get_readings(self) -> TQuadDetectorReadings:
        return self.readings

    def get_operation_mode(self) -> str:
        return "monitor"

    def close(self) -> None:
        self.closed += 1

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"the driver called {name}, which is not a read")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[_FakeKinesisQuadDetector]:
    _FakeKinesisQuadDetector.instances = []
    _FakeKinesisQuadDetector.model_no = "KPA101"
    monkeypatch.setattr(thorlabs, "KinesisQuadDetector", _FakeKinesisQuadDetector)
    return _FakeKinesisQuadDetector


def test_reads_the_identity_and_the_beam(fake: type[_FakeKinesisQuadDetector]) -> None:
    qd = ThorlabsQuadrantDetector("qd", conn="69254981", timeout_s=2.0)

    assert isinstance(qd, QuadrantDetector)
    (inst,) = fake.instances
    assert (inst.conn, inst.timeout) == ("69254981", 2.0)
    assert (qd.model, qd.serial_number, qd.firmware) == ("KPA101", "69254981", "2.0.3")
    assert (qd.x_diff, qd.y_diff, qd.sum) == (0.25, -0.5, 4.0)
    assert qd.operation_mode == "monitor"
    qd.dispose()


def test_dispose_closes_once_and_then_reads_fail(fake: type[_FakeKinesisQuadDetector]) -> None:
    qd = ThorlabsQuadrantDetector("qd", conn="69254981")

    qd.dispose()
    qd.dispose()

    assert fake.instances[0].closed == 1
    with pytest.raises(RuntimeError, match="closed"):
        _ = qd.sum


def test_rejects_other_kinesis_controllers_and_closes_them(fake: type[_FakeKinesisQuadDetector]) -> None:
    fake.model_no = "KDC101"

    with pytest.raises(RuntimeError, match="unsupported Kinesis controller 'KDC101'"):
        ThorlabsQuadrantDetector("qd", conn="27000001")

    assert fake.instances[0].closed == 1


@pytest.mark.parametrize("timeout_s", [0.0, -1.0, float("inf"), float("nan")])
def test_rejects_an_invalid_timeout_before_connecting(fake: type[_FakeKinesisQuadDetector], timeout_s: float) -> None:
    with pytest.raises(ValueError, match="timeout_s must be finite and positive"):
        ThorlabsQuadrantDetector("qd", conn="69254981", timeout_s=timeout_s)

    assert not fake.instances
