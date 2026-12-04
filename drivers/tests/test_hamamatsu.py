"""Hardware-free tests for the Hamamatsu DCAM Voxel driver (vxl_drivers.cameras.dcam.HamamatsuCamera), against
the fake ORCA-Flash4.0 V3 runtime in dcam_fake.py."""

import inspect
from typing import Any, cast

import numpy as np
import pytest
from dcam_fake import orca_properties, pattern
from rigup.device._checks import check_pairing
from rigup.interface import describe_properties, properties_of
from vxl_drivers.cameras.dcam import HamamatsuCamera, hamamatsu
from vxl_drivers.cameras.dcam.sdk.features import BASE_MAPPED, FEATURES, DcamFeatures

from vxl.devices.base import DeviceType
from vxl.devices.camera import AreaCamera, AreaCameraController, AreaROI, TriggerMode, TriggerPolarity


@pytest.fixture
def cam(fake_dcam):
    c = HamamatsuCamera(device_id="camera", serial="303083")
    yield c
    c.dispose()
    assert fake_dcam.open_index is None


# ---- feature table ---------------------------------------------------------------------
def test_feature_table_covers_every_camera_property():
    """Every property the camera reports is either generated from FEATURES or mapped onto the base API."""
    camera = {p.name for p in orca_properties()}
    table = {f.node for f in FEATURES}
    assert table | BASE_MAPPED == camera
    assert not table & BASE_MAPPED
    assert len({f.attr for f in FEATURES}) == len(FEATURES)


def test_feature_attrs_do_not_shadow_base_api():
    attrs = {f.attr for f in FEATURES}
    assert not attrs & set(dir(AreaCamera))
    for (
        attr
    ) in attrs:  # the driver's own members do not replace the mixin's (rigup copies them, wrapped, onto the class)
        assert inspect.unwrap(getattr(HamamatsuCamera, attr).fget) is getattr(DcamFeatures, attr).fget


def test_interface():
    """rigup reads the driver as an area camera: the generated properties are streams, model and versions are
    facts, and no name clashes with the area camera controller's."""
    check_pairing(HamamatsuCamera, AreaCameraController)
    props = properties_of(HamamatsuCamera)
    assert {f.attr for f in FEATURES} <= props.keys()
    assert {"sensor", "model", "versions", "hardware_trigger_source", "sensor_temperature_c"} <= props.keys()


def test_interface_described(cam):
    assert cam.kind == DeviceType.AREA_CAMERA
    info = describe_properties(cam)
    assert info["model"].stream is None
    assert info["versions"].stream is None
    assert info["sensor_mode"].stream == "normal"
    assert info["sensor_mode"].access == "rw"
    assert info["master_pulse_interval_ms"].stream == "slow"
    assert info["master_pulse_interval_ms"].units == "ms"
    assert info["conversion_factor_coeff"].access == "ro"


def test_every_property_readable(cam):
    values = {}
    for name in properties_of(type(cam)):
        values[name] = getattr(cam, name)
    assert values["sensor_mode"] == "AREA"
    assert values["output_trigger_3_kind"] == "LOW"
    assert values["timing_readout_time_ms"] == pytest.approx(24.994, abs=1e-3)
    assert values["line_interval_us"] == pytest.approx(9.744, abs=1e-3)


def test_unavailable_property_is_value_error(cam, fake_dcam):
    del fake_dcam.props[fake_dcam.p("MASTER PULSE MODE").id]
    with pytest.raises(ValueError, match="not available"):
        _ = cam.master_pulse_mode


def test_generated_enum_roundtrip(cam):
    assert set(cam.hot_pixel_correct_level.options) == {"STANDARD", "MINIMUM", "AGGRESSIVE"}
    cam.hot_pixel_correct_level = "AGGRESSIVE"
    assert cam.hot_pixel_correct_level == "AGGRESSIVE"
    with pytest.raises(ValueError, match="1 of"):  # rigup choice: refused, the value is unchanged
        cam.hot_pixel_correct_level = "NOPE"
    assert cam.hot_pixel_correct_level == "AGGRESSIVE"


def test_generated_float_scaled_to_ms(cam, fake_dcam):
    cam.output_trigger_2_delay_ms = 1.5
    assert fake_dcam.val("OUTPUT TRIGGER DELAY[1]") == pytest.approx(0.0015)
    assert float(cam.output_trigger_2_delay_ms) == pytest.approx(1.5)
    assert cast("Any", cam.output_trigger_2_delay_ms).maximum == pytest.approx(10_000)
    assert cast("Any", cam.output_trigger_2_delay_ms).step == pytest.approx(0.001)


def test_generated_int_roundtrip(cam):
    cam.trigger_times = 5
    assert int(cam.trigger_times) == 5
    assert cast("Any", cam.trigger_times).maximum == 10000


def test_read_only_features_have_no_setter(cam):
    with pytest.raises(AttributeError):
        cam.conversion_factor_coeff = 1.0


def test_dynamic_access_checked_at_call(cam):
    with pytest.raises(ValueError, match="not writable"):
        cam.line_interval_us = 20.0  # read-only in AREA mode
    assert list(cam.readout_direction.options) == ["DIVERGE"]
    cam.sensor_mode = "PROGRESSIVE"
    assert set(cam.readout_direction.options) == {"FORWARD", "BACKWARD"}
    cam.readout_direction = "BACKWARD"
    assert cam.readout_direction == "BACKWARD"
    cam.line_interval_us = 20.0
    assert float(cam.line_interval_us) == pytest.approx(20.0, abs=0.01)


# ---- open ------------------------------------------------------------------------------
def test_open_reads_static_info(cam):
    assert cam.sensor.size_px.x == 2048
    assert cam.sensor.size_px.y == 2048
    assert cam.sensor.pixel_um.x == 6.5
    assert cam.sensor.pixel_um.y == 6.5
    assert cam.model == "ORCA-Flash4.0 V3 (C13440-20CU)"
    assert cam.versions["bus"] == "USB3"
    assert cam.versions["cameraversion"] == "4.31.B"
    assert cam.sensor_temperature_c == -10
    assert set(cam.hardware_trigger_source.options) == {"EXTERNAL", "SOFTWARE", "MASTER PULSE"}


@pytest.mark.usefixtures("fake_dcam")
def test_pixel_size_override():
    c = HamamatsuCamera(device_id="camera", serial="303083", pixel_size_um={"x": 4.6, "y": 4.6})
    assert c.sensor.pixel_um.x == 4.6
    c.dispose()


def test_open_resets_trigger_source(fake_dcam):
    fake_dcam.p("TRIGGER SOURCE").value = 2  # EXTERNAL left over from a previous session
    c = HamamatsuCamera(device_id="camera", serial="303083")
    assert fake_dcam.text("TRIGGER SOURCE") == "INTERNAL"
    c.dispose()


@pytest.mark.usefixtures("fake_dcam")
def test_wrong_serial():
    with pytest.raises(RuntimeError, match="not found"):
        HamamatsuCamera(device_id="camera", serial="999")


@pytest.mark.usefixtures("fake_dcam")
def test_fetch_devices():
    devices = hamamatsu.fetch_devices()
    assert list(devices) == ["303083"]
    assert devices["303083"]["model"] == "C13440-20CU"


def test_dispose_idempotent(fake_dcam):
    c = HamamatsuCamera(device_id="camera", serial="303083")
    c.dispose()
    c.dispose()
    assert fake_dcam.calls.count("close") == 1


# ---- base API mapping ------------------------------------------------------------------
def test_exposure_ms(cam, fake_dcam):
    cam.exposure_time_ms = 2.5
    assert fake_dcam.val("EXPOSURE TIME") == pytest.approx(0.0025)
    assert float(cam.exposure_time_ms) == pytest.approx(2.5)
    assert cast("Any", cam.exposure_time_ms).minimum == pytest.approx(1.003669)
    cam.exposure_time_ms = 1e9  # clamps to the maximum
    assert float(cam.exposure_time_ms) == pytest.approx(cast("Any", cam.exposure_time_ms).maximum)


def test_frame_rate_follows_exposure_in_area_mode(cam):
    cam.exposure_time_ms = 100
    assert float(cam.frame_rate_hz) == pytest.approx(10.0, rel=1e-4)
    with pytest.raises(ValueError, match="not writable"):
        cam.frame_rate_hz = 5.0  # set by the exposure in AREA mode


def test_frame_rate_writable_in_lightsheet(cam, fake_dcam):
    cam.sensor_mode = "PROGRESSIVE"
    fake_dcam.p("INTERNAL FRAME RATE").min, fake_dcam.p("INTERNAL FRAME RATE").max = 20, 33
    cam.frame_rate_hz = 25.0
    assert float(cam.frame_rate_hz) == pytest.approx(25.0)


def test_binning(cam):
    assert list(cam.binning.options) == [1, 2, 4]
    cam.binning = 2
    assert int(cam.binning) == 2
    assert cam.frame_size_px.x == 1024
    assert cam.frame_size_px.y == 1024
    with pytest.raises(ValueError, match="Invalid binning"):
        hamamatsu.HamamatsuCamera.__dict__["binning"].raw_setter(cam, 3)  # bypass rigup's option check
    cam.sensor_mode = "PROGRESSIVE"  # light-sheet readout: 1x1 only, forced by the camera
    assert list(cast("Any", cam.binning).options) == [1]
    assert int(cam.binning) == 1


def test_pixel_format(cam):
    assert set(cam.pixel_format.options) == {"MONO8", "MONO12", "MONO16"}
    cam.pixel_format = "MONO12"
    assert str(cam.pixel_format) == "MONO12"
    assert int(cam.bit_per_channel) == 12
    assert cam.pixel_type.value == "uint16"
    cam.pixel_format = "MONO8"
    assert cam.pixel_type.value == "uint8"
    with pytest.raises(ValueError, match="MONO10"):
        hamamatsu.HamamatsuCamera.__dict__["pixel_format"].raw_setter(cam, "MONO10")


def test_roi_in_sensor_pixels_at_any_binning(cam, fake_dcam):
    got = cam.update_roi(AreaROI(x=256, y=512, w=1024, h=1000))
    assert (got.x, got.y, got.w, got.h) == (256, 512, 1024, 1000)
    assert fake_dcam.text("SUBARRAY MODE") == "ON"
    cam.binning = 2
    assert cam.roi == got
    assert (cam.frame_size_px.x, cam.frame_size_px.y) == (512, 500)
    assert cam.roi_grid.h.step == 4
    assert cam.roi_grid.v.min == 4


def test_roi_snaps_to_grid(cam):
    got = cam.update_roi(AreaROI(x=3, y=5, w=1001, h=999))
    assert got.x % 4 == 0
    assert got.y % 4 == 0
    assert got.w % 4 == 0
    assert got.h % 4 == 0


def test_roi_moves_without_invalid_subarray(cam):
    """Moving a ROI to where the old size would not fit works: the subarray is written with its mode OFF."""
    cam.update_roi(AreaROI(x=0, y=0, w=2000, h=2000))
    got = cam.update_roi(AreaROI(x=1500, y=1500, w=400, h=400))
    assert (got.x, got.y, got.w, got.h) == (1500, 1500, 400, 400)


def test_reset_roi_turns_subarray_off(cam, fake_dcam):
    cam.update_roi(AreaROI(x=256, y=256, w=512, h=512))
    full = cam.reset_roi()
    assert (full.w, full.h) == (2048, 2048)
    assert fake_dcam.text("SUBARRAY MODE") == "OFF"


def test_trigger_configuration(cam, fake_dcam):
    cam.allocate_buffer()
    cam.start(trigger_mode=TriggerMode.ON, trigger_polarity=TriggerPolarity.FALLING_EDGE)
    assert fake_dcam.text("TRIGGER SOURCE") == "EXTERNAL"
    assert fake_dcam.text("TRIGGER POLARITY") == "NEGATIVE"
    cam.stop()
    cam.hardware_trigger_source = "MASTER PULSE"
    cam.start(trigger_mode=TriggerMode.ON, trigger_polarity=TriggerPolarity.RISING_EDGE)
    assert fake_dcam.text("TRIGGER SOURCE") == "MASTER PULSE"
    assert fake_dcam.text("TRIGGER POLARITY") == "POSITIVE"
    cam.stop()
    cam.start(trigger_mode=TriggerMode.OFF)
    assert fake_dcam.text("TRIGGER SOURCE") == "INTERNAL"
    cam.stop()


# ---- acquisition -----------------------------------------------------------------------
def test_free_run_frames_and_stream_info(cam):
    assert cam.stream_info is None
    cam.start(trigger_mode=TriggerMode.OFF)
    out = np.empty((2048, 2048), np.uint16)
    for i in range(5):
        cam.grab_frame(out=out)
        np.testing.assert_array_equal(out, pattern(i, 2048, 2048))
    info = cam.stream_info
    cam.stop()
    assert info is not None
    assert info.frame_index == 5
    assert info.dropped_frames == 0
    assert info.input_buffer_size + info.output_buffer_size == cam._ring.slots
    assert cam.stream_info is None


def test_ring_sized_from_buffer_size(cam, fake_dcam):
    cam.BUFFER_SIZE_MB = 84  # ~10 full 16-bit frames
    cam.allocate_buffer()
    assert cam._ring.slots == 10
    assert "alloc 10" in fake_dcam.calls


def test_dropped_frames_reported(cam, fake_dcam):
    fake_dcam.frames_per_wait = 0
    cam.BUFFER_SIZE_MB = 34  # 4 slots
    cam.start(trigger_mode=TriggerMode.OFF)
    fake_dcam.produce(2)
    out = np.empty((2048, 2048), np.uint16)
    cam.grab_frame(out=out)
    fake_dcam.produce(8, skip=3)
    cam.grab_frame(out=out)
    info = cam.stream_info
    cam.stop()
    ring = cam._ring
    assert ring.missed == 3
    assert ring.overflow == 6
    assert info.dropped_frames == 9
    assert fake_dcam.stamp == ring.r + ring.backlog() + ring.missed  # every camera frame (r includes overflow)


def test_frame_count_stops_capture(cam, fake_dcam):
    cam.start(frame_count=3, trigger_mode=TriggerMode.OFF)
    frames = [cam.grab_frame_owned() for _ in range(3)]
    assert [int(f[0, 0]) for f in frames] == [0, 7, 14]
    assert not fake_dcam.capturing
    assert "stop" in fake_dcam.calls
    with pytest.raises(RuntimeError, match="not capturing"):
        cam.grab_frame_owned()


def test_software_trigger(cam, fake_dcam):
    cam.hardware_trigger_source = "SOFTWARE"
    cam.BUFFER_SIZE_MB = 34  # 4 slots: the grab timeout (2 x ring duration, at least 2 s) stays at 2 s
    out = np.empty((2048, 2048), np.uint16)
    cam.start(trigger_mode=TriggerMode.ON)
    for _ in range(3):
        cam.software_trigger()
        cam.grab_frame(out=out)
    with pytest.raises(TimeoutError):
        cam.grab_frame(out=out)  # no trigger, no frame
    cam.stop()
    assert fake_dcam.fired == 3
    assert cam._ring.r == 3


def test_layout_change_releases_and_reallocates_buffer(cam, fake_dcam):
    """BINNING / ROI / pixel format cannot change while DCAM holds a buffer (NOTSTABLE): the driver releases
    its ring, and the next start allocates one for the new frame size."""
    cam.start(trigger_mode=TriggerMode.OFF)
    cam.grab_frame_owned()
    cam.stop()
    assert fake_dcam.slots
    cam.binning = 2
    assert int(cam.binning) == 2
    assert not fake_dcam.slots
    cam.update_roi(AreaROI(x=0, y=0, w=1024, h=512))
    cam.pixel_format = "MONO12"
    cam.start(trigger_mode=TriggerMode.OFF)
    frame = cam.grab_frame_owned()
    cam.stop()
    assert frame.shape == (256, 512)
    np.testing.assert_array_equal(frame, pattern(0, 256, 512))


def test_layout_change_while_capturing_refused(cam):
    cam.start(trigger_mode=TriggerMode.OFF)
    cam.binning = 2  # logged, not applied: DCAM is BUSY
    assert int(cam.binning) == 1
    with pytest.raises(ValueError, match="IMAGE PIXEL TYPE"):
        cam.pixel_format = "MONO8"
    cam.exposure_time_ms = 5.0  # ACCESSBUSY properties still change during capture
    assert float(cam.exposure_time_ms) == pytest.approx(5.0)
    cam.stop()


def test_multi_view_mode_refused(cam):
    cam.sensor_mode = "SPLIT VIEW"
    with pytest.raises(RuntimeError, match="several views"):
        cam.start(trigger_mode=TriggerMode.OFF)


def test_stop_without_start_is_safe(cam):
    cam.stop()
    cam.free_buffer()


async def test_controller_reads_every_property(fake_dcam):
    """The area camera controller runs the driver: every property reads, as when rigup builds the device, and closing
    the controller disposes the camera."""
    controller = HamamatsuCamera(device_id="camera", serial="303083").make_controller()
    try:
        assert isinstance(controller, AreaCameraController)
        results = await controller.get_props()
        assert not results.errors
        assert results.ok["sensor_mode"].value == "AREA"
        assert set(results.ok) >= {f.attr for f in FEATURES}
    finally:
        await controller.close()
    assert fake_dcam.open_index is None
