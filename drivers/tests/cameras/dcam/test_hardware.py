"""Hardware tests for the Hamamatsu DCAM driver (vxl_drivers.cameras.dcam.HamamatsuCamera).

Skipped unless ``HAMAMATSU_SERIAL`` is set. Needs the DCAM-API runtime (``dcamapi.dll``) and the camera's
DCAM module installed; close HCImage and every other DCAM application first::

    HAMAMATSU_SERIAL=303083 uv run pytest -m hardware drivers/tests/cameras/dcam/test_hardware.py -v

Written against an ORCA-Flash4.0 V3 (C13440-20CU) on USB3: 2048x2048, 40 fps at full frame in 16 bit.
"""

from __future__ import annotations

import os
import time
from typing import Any, cast

import numpy as np
import pytest
from rigup.interface import properties_of
from vxl_core.devices.camera import AreaROI, TriggerMode
from vxl_drivers.cameras.dcam import HamamatsuCamera

SERIAL = os.environ.get("HAMAMATSU_SERIAL")
pytestmark = [
    pytest.mark.hardware,
    pytest.mark.skipif(not SERIAL, reason="set HAMAMATSU_SERIAL to run Hamamatsu hardware tests"),
]

FREE_RUN_S = float(os.environ.get("HAMAMATSU_FREE_RUN_S", "20"))


def _open(**kw) -> Any:  # Any: the generated DCAM properties are attached at import, not declared
    return HamamatsuCamera(device_id="camera", serial=cast("str", SERIAL), **kw)


def test_open_close_repeated():
    """Runs before the module fixture opens the camera (tests run in file order)."""
    for _ in range(5):
        cam = _open()
        assert cam.sensor.size_px.x == 2048
        cam.dispose()
        cam.dispose()  # idempotent


@pytest.fixture(scope="module")
def cam():
    c = _open()
    saved: dict[str, Any] = {k: str(getattr(c, k)) for k in ("sensor_mode", "pixel_format", "hot_pixel_correct_level")}
    saved.update(exposure_time_ms=float(c.exposure_time_ms), binning=int(c.binning), readout_speed=int(c.readout_speed))
    saved["roi"] = c.roi
    c.sensor_mode = "AREA"
    c.pixel_format = "MONO16"
    c.readout_speed = 2
    c.binning = 1
    c.reset_roi()
    c.exposure_time_ms = 1.0
    yield c
    c.stop()
    for k in ("sensor_mode", "pixel_format", "binning", "readout_speed", "exposure_time_ms", "hot_pixel_correct_level"):
        setattr(c, k, saved[k])
    c.update_roi(saved["roi"])
    c.dispose()


def _free_run(cam, seconds: float, consumer_sleep_s: float = 0.0):
    """Free-run for ``seconds`` after the first frame (the camera's start-up time varies, up to ~0.5 s).
    Returns frames grabbed, seconds from the first frame to the last, stream info and the last frame."""
    out = np.empty((cam.frame_size_px.y, cam.frame_size_px.x), cam.pixel_type.dtype)
    cam.start(trigger_mode=TriggerMode.OFF)
    try:
        cam.grab_frame(out=out)
        n, t0 = 1, time.perf_counter()
        while time.perf_counter() - t0 < seconds:
            cam.grab_frame(out=out)
            n += 1
            if consumer_sleep_s:
                time.sleep(consumer_sleep_s)
        el = time.perf_counter() - t0
        info = cam.stream_info
    finally:
        cam.stop()
    return n, el, info, out


def test_identity(cam):
    assert cam.sensor.size_px.x == 2048
    assert cam.sensor.size_px.y == 2048
    assert cam.sensor.pixel_um.x == 6.5
    assert "ORCA" in cam.model
    assert cam.versions["bus"] == "USB3"
    assert cam.pixel_type.value == "uint16"
    assert -40 < cam.sensor_temperature_c < 60
    assert str(cam.frame_stamp_producer) == "IMAGING DEVICE"


@pytest.mark.usefixtures("cam")
def test_second_open_refused():
    """DCAM opens a camera once; a second driver instance fails instead of sharing it."""
    with pytest.raises(RuntimeError):
        _open()


def test_wrong_serial_raises():
    with pytest.raises(RuntimeError, match="not found"):
        HamamatsuCamera(device_id="camera", serial="NOT-A-SERIAL")


def test_all_properties_readable(cam):
    """Every published property can be read or reports a clear 'not available' ValueError."""
    errors = {}
    for name in properties_of(type(cam)):
        try:
            getattr(cam, name)
        except ValueError as exc:
            errors[name] = str(exc)
    assert not errors, errors


def test_exposure_roundtrip_and_clamp(cam):
    cam.exposure_time_ms = 2.5
    assert float(cam.exposure_time_ms) == pytest.approx(2.5, abs=0.01)  # the camera rounds to line times
    cam.exposure_time_ms = 1e9
    assert float(cam.exposure_time_ms) == pytest.approx(cast("Any", cam.exposure_time_ms).maximum, rel=1e-6)
    cam.exposure_time_ms = 100.0
    assert float(cam.frame_rate_hz) == pytest.approx(10.0, rel=0.01)  # AREA: exposure sets the frame rate
    with pytest.raises(ValueError, match="not writable"):
        cam.frame_rate_hz = 5.0
    cam.exposure_time_ms = 1.0
    assert float(cam.frame_rate_hz) == pytest.approx(40.0, rel=0.01)


def test_binning_and_roi(cam):
    for b in (2, 4, 1):
        cam.binning = b
        assert int(cam.binning) == b
        f = cam.frame_size_px
        assert (f.x, f.y) == (cam.image_width_px, cam.image_height_px) == (2048 // b, 2048 // b)
    got = cam.update_roi(AreaROI(x=256, y=512, w=1024, h=1000))
    assert (got.x, got.y, got.w, got.h) == (256, 512, 1024, 1000)
    assert (cam.image_width_px, cam.image_height_px) == (1024, 1000)
    cam.binning = 2
    assert cam.roi == got
    assert (cam.image_width_px, cam.image_height_px) == (512, 500)
    cam.binning = 1
    moved = cam.update_roi(AreaROI(x=1500, y=1500, w=400, h=400))
    assert (moved.x, moved.y) == (1500, 1500)
    snapped = cam.update_roi(AreaROI(x=3, y=5, w=1001, h=999))
    assert snapped.w % 4 == 0
    assert snapped.x % 4 == 0
    assert snapped.y % 4 == 0
    assert (cam.image_width_px, cam.image_height_px) == (snapped.w, snapped.h)
    cam.reset_roi()
    assert cam.roi.w == 2048
    assert str(cam._dev.fetch_remote("SUBARRAY MODE", str)) == "OFF"


def test_snap_dark_frame(cam):
    cam.start(frame_count=1, trigger_mode=TriggerMode.OFF)
    frame = cam.grab_frame_owned()
    assert frame.shape == (2048, 2048)
    assert frame.dtype == np.uint16
    assert 50 < frame.mean() < 4000
    assert frame.std() > 0


@pytest.mark.parametrize(("fmt", "dtype", "maxval"), [("MONO8", np.uint8, 255), ("MONO12", np.uint16, 4095)])
def test_pixel_formats(cam, fmt, dtype, maxval):
    cam.start(frame_count=1, trigger_mode=TriggerMode.OFF)
    ref = cam.grab_frame_owned().astype(np.float64)  # MONO16
    cam.pixel_format = fmt
    try:
        cam.start(frame_count=1, trigger_mode=TriggerMode.OFF)
        frame = cam.grab_frame_owned()
    finally:
        cam.pixel_format = "MONO16"
    assert frame.dtype == dtype
    assert frame.shape == (2048, 2048)
    assert frame.max() <= maxval
    if fmt == "MONO12":  # the 12-bit output is the 16-bit value / 16: an unpack error would not be
        assert frame.mean() == pytest.approx(ref.mean() / 16, rel=0.1)
        assert np.abs(np.diff(frame.astype(np.int32), axis=1)).mean() < 2


def test_free_run_no_drops(cam):
    expected = float(cam.frame_rate_hz)
    n, el, info, _ = _free_run(cam, FREE_RUN_S)
    assert info is not None
    assert info.dropped_frames == 0, f"{info} after {n} frames"
    assert info.frame_index == n
    assert (n - 1) / el == pytest.approx(expected, rel=0.03)
    assert cam._ring.last_framestamp == cam._ring.stamp0 + n - 1


def test_stop_restart(cam):
    for _ in range(3):
        n, _, info, _ = _free_run(cam, 1.0)
        assert n > 30
        assert info.dropped_frames == 0


def test_forced_drop_detected(cam):
    """A consumer slower than the camera overflows a small ring; every captured frame is accounted for."""
    cam.BUFFER_SIZE_MB = 70  # 8 full frames
    cam.allocate_buffer()
    try:
        n, _, _, _ = _free_run(cam, 3.0, consumer_sleep_s=0.1)  # ~10 fps consumer vs 40 fps camera
        ring = cam._ring
        assert ring.slots == 8
        assert ring.overflow > 50
        assert ring.missed == 0
        assert ring.r == n + ring.overflow
        assert ring.last_framestamp == ring.stamp0 + ring.r - 1  # camera counter agrees with DCAM's count
    finally:
        del cam.BUFFER_SIZE_MB
        cam.allocate_buffer()


def test_consumer_stalls_absorbed(cam):
    """Consumer stalls shorter than the ring lose nothing (2 s stall, 244-frame / 6 s ring at 40 fps)."""
    out = np.empty((2048, 2048), np.uint16)
    cam.start(trigger_mode=TriggerMode.OFF)
    try:
        for i in range(1, 201):
            cam.grab_frame(out=out)
            if i == 50:
                time.sleep(2.0)
    finally:
        cam.stop()
    assert cam._ring.overflow + cam._ring.missed == 0
    assert cam._ring.r == 200


def test_software_trigger(cam):
    cam.hardware_trigger_source = "SOFTWARE"
    out = np.empty((2048, 2048), np.uint16)
    cam.BUFFER_SIZE_MB = 70  # short grab timeout (2 s)
    cam.allocate_buffer()
    cam.start(trigger_mode=TriggerMode.ON)
    try:
        # the camera can ignore triggers for up to ~0.5 s after a start (seen about 1 start in 20)
        t0 = time.perf_counter()
        while cam._ring.poll() == 0 and time.perf_counter() - t0 < 2.0:
            cam.software_trigger()
            time.sleep(0.05)
        while cam._ring.r < cam._ring.poll():
            cam.grab_frame(out=out)
        first = cam._ring.r
        assert first >= 1
        for _ in range(5):
            cam.software_trigger()
            cam.grab_frame(out=out)
        with pytest.raises(TimeoutError):
            cam.grab_frame(out=out)  # no trigger, no frame
        assert cam._ring.r == first + 5
        assert cam._ring.overflow == 0
    finally:
        cam.stop()
        cam._configure_trigger_mode(TriggerMode.OFF)
        cam.hardware_trigger_source = "EXTERNAL"
        del cam.BUFFER_SIZE_MB
        cam.allocate_buffer()


def test_generated_features_roundtrip(cam):
    prev = str(cam.hot_pixel_correct_level)
    other = next(o for o in cam.hot_pixel_correct_level.options if o != prev)
    cam.hot_pixel_correct_level = other
    assert str(cam.hot_pixel_correct_level) == other
    cam.hot_pixel_correct_level = prev
    d = float(cam.output_trigger_1_delay_ms)
    cam.output_trigger_1_delay_ms = 1.5
    assert float(cam.output_trigger_1_delay_ms) == pytest.approx(1.5, abs=1e-3)
    cam.output_trigger_1_delay_ms = d
    with pytest.raises(AttributeError):
        cam.conversion_factor_coeff = 1.0


def test_lightsheet_mode(cam):
    """PROGRESSIVE (light-sheet) readout: line interval and frame rate writable, readout direction selectable."""
    cam._configure_trigger_mode(TriggerMode.OFF)  # the frame rate is read-only under any trigger source
    cam.sensor_mode = "PROGRESSIVE"
    try:
        assert list(cam.binning.options) == [1]
        assert set(cam.readout_direction.options) == {"FORWARD", "BACKWARD"}
        cam.line_interval_us = 20.0
        assert float(cam.line_interval_us) == pytest.approx(20.0, rel=0.01)
        cam.frame_rate_hz = float(cam.frame_rate_hz.minimum) + 1
        cam.start(frame_count=2, trigger_mode=TriggerMode.OFF)
        frame = cam.grab_frame_owned()
        assert frame.shape == (2048, 2048)
        assert frame.std() > 0
        cam.grab_frame_owned()
    finally:
        cam.stop()
        cam.sensor_mode = "AREA"


def test_multi_view_mode_refused(cam):
    cam.sensor_mode = "SPLIT VIEW"
    try:
        with pytest.raises(RuntimeError, match="several views"):
            cam.start(trigger_mode=TriggerMode.OFF)
    finally:
        cam.sensor_mode = "AREA"
