"""The simulated scan controller: a pass lasts ``time_scale`` seconds, so tests of whole scans stay fast."""

import time

from seqsweep.devices.scan_controller.simulated import SimulatedScanController
from seqsweep.job_model import DerivedScan, ScanDirection, ScanPassConfig

PASS = ScanPassConfig(scan_start_mm=125.0, scan_end_mm=178.75, scan_margin_mm=6.0, line_rate_hz=470000)
DERIVED = DerivedScan(
    scan_axis="x",
    pixel_size_um=0.25,
    scan_speed_mm_s=117.5,
    scan_margin_mm=6.0,
    tdi_image_width_um=1088.0,
    capture_mm=53.75,
    travel_mm=65.75,
    line_count=215000,
)


def _pass_seconds(time_scale: float) -> float:
    controller = SimulatedScanController("acs", move_velocity_mm_s=50, time_scale=time_scale)
    controller.configure(PASS, DERIVED)
    started = time.monotonic()
    controller.run(ScanDirection.FORWARD)
    return time.monotonic() - started


def test_a_pass_lasts_time_scale_seconds():
    assert _pass_seconds(0.3) >= 0.3


def test_a_pass_with_a_small_time_scale_is_quick():
    assert _pass_seconds(0.001) < 0.5
