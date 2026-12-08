"""Tests against a real Thorlabs KPA101-family quadrant detector controller, through pylablib.

    KPA101_CONN=69254981 pytest -m hardware drivers/tests/test_thorlabs_quadrant_detector_hardware.py -v

``KPA101_CONN`` is the controller's serial number or serial port. Close the Kinesis GUI first. The tests only read
the controller, and check that its operation mode is the same before and after.
"""

import os
import statistics
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from math import isfinite

import pytest
from pylablib.devices.Thorlabs import KinesisQuadDetector
from vxl_drivers.quadrant_detectors.thorlabs import SUPPORTED_MODELS, ThorlabsQuadrantDetector

from vxl.devices.quadrant_detector import QuadrantDetector

CONN = os.environ.get("KPA101_CONN", "")

pytestmark = [pytest.mark.hardware, pytest.mark.skipif(not CONN, reason="set KPA101_CONN to run")]

MODES = {"monitor", "open_loop", "closed_loop", "auto_loop"}
DIFF_FULL_SCALE_V = 10.0  # APT reports the differences as int16 scaled to +/-10 V
SUM_FULL_SCALE_V = 20.0  # and the sum as uint16 scaled to 0 to 20 V


def _raw_mode() -> str:
    inst = KinesisQuadDetector(CONN)
    try:
        return str(inst.get_operation_mode())
    finally:
        inst.close()


@pytest.fixture(scope="module")
def mode_before() -> str:
    return _raw_mode()


@pytest.fixture
def qd(mode_before: str) -> Iterator[ThorlabsQuadrantDetector]:  # noqa: ARG001 - read the mode before any open
    detector = ThorlabsQuadrantDetector("qd", conn=CONN, timeout_s=3.0)
    yield detector
    detector.dispose()


def test_identity(qd: ThorlabsQuadrantDetector) -> None:
    assert isinstance(qd, QuadrantDetector)
    assert qd.model in SUPPORTED_MODELS
    if CONN.isdigit():
        assert qd.serial_number == CONN
    assert qd.firmware


def test_operation_mode_is_read_unchanged(qd: ThorlabsQuadrantDetector, mode_before: str) -> None:
    assert qd.operation_mode in MODES
    assert qd.operation_mode == mode_before


def test_signals_are_finite_and_in_range(qd: ThorlabsQuadrantDetector) -> None:
    x, y, total = qd.x_diff, qd.y_diff, qd.sum
    assert all(isinstance(value, float) and isfinite(value) for value in (x, y, total))
    assert -DIFF_FULL_SCALE_V <= x <= DIFF_FULL_SCALE_V
    assert -DIFF_FULL_SCALE_V <= y <= DIFF_FULL_SCALE_V
    assert 0.0 <= total <= SUM_FULL_SCALE_V


def test_repeated_reads_are_stable(qd: ThorlabsQuadrantDetector) -> None:
    """Not a noise spec: catches garbage frames or unscaled counts, assuming a static beam."""
    samples = [(qd.x_diff, qd.y_diff, qd.sum) for _ in range(50)]
    for axis, name in enumerate(("x_diff", "y_diff", "sum")):
        values = [sample[axis] for sample in samples]
        print(f"{name}: mean {statistics.fmean(values):+.4f} V, sd {statistics.pstdev(values):.4f} V")
        assert statistics.pstdev(values) < 0.5


def test_read_latency(qd: ThorlabsQuadrantDetector) -> None:
    n = 50
    t0 = time.perf_counter()
    for _ in range(n):
        _ = qd.sum
    per_read_ms = (time.perf_counter() - t0) / n * 1e3
    print(f"{per_read_ms:.1f} ms per read")
    assert per_read_ms < 100


def test_concurrent_reads_are_serialized(qd: ThorlabsQuadrantDetector) -> None:
    getters = [lambda: qd.x_diff, lambda: qd.y_diff, lambda: qd.sum, lambda: qd.operation_mode]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: getters[i % len(getters)](), range(200)))
    assert all(r in MODES if isinstance(r, str) else isfinite(r) for r in results)


def test_dispose_releases_the_controller_and_blocks_reads() -> None:
    qd = ThorlabsQuadrantDetector("qd", conn=CONN)
    qd.dispose()
    qd.dispose()
    with pytest.raises(RuntimeError, match="closed"):
        _ = qd.x_diff
    with pytest.raises(RuntimeError, match="closed"):
        _ = qd.operation_mode
    reopened = ThorlabsQuadrantDetector("qd", conn=CONN)  # fails if the first dispose leaked the handle
    try:
        assert isfinite(reopened.sum)
    finally:
        reopened.dispose()


def test_an_unknown_serial_fails() -> None:
    with pytest.raises(Exception):  # noqa: B017, PT011 - pylablib's error type depends on the backend
        ThorlabsQuadrantDetector("qd", conn="99999999", timeout_s=1.0)


def test_operation_mode_is_unchanged_after_the_tests(mode_before: str) -> None:
    assert _raw_mode() == mode_before
