"""Hamamatsu camera settings and controller integration."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from vxl_core.devices.camera import AreaCamera, AreaCameraController, AreaROI, TriggerMode
from vxl_drivers.cameras.dcam import HamamatsuCamera, hamamatsu
from vxl_drivers.cameras.dcam.hamamatsu import HamamatsuDevice
from vxl_drivers.cameras.dcam.sdk.dcam import Dcam, DCAMError
from vxl_drivers.cameras.dcam.sdk.dcamapi import DCAMBUF_FRAME, DCAMERR
from vxl_drivers.cameras.dcam.sdk.features import BASE_MAPPED, FEATURES
from vxlib.issues import describe_chain


@pytest.fixture
def camera(monkeypatch: pytest.MonkeyPatch) -> tuple[HamamatsuCamera, Mock]:
    """Open the driver against fixed adapter replies and record the commands it sends."""
    adapter = Mock(spec=Dcam)
    adapter.get.side_effect = {
        "IMAGE DETECTOR PIXEL NUM HORZ": 2048,
        "IMAGE DETECTOR PIXEL NUM VERT": 2048,
        "TRIGGER SOURCE": "INTERNAL",
        "BINNING": "1x1",
        "SUBARRAY MODE": "OFF",
        "IMAGE PIXEL TYPE": "MONO16",
        "EXPOSURE TIME": 0.010,
        "INTERNAL FRAME RATE": 40.0,
        "NUMBER OF VIEW": 1,
        "IMAGE WIDTH": 2048,
        "IMAGE HEIGHT": 2048,
        "BUFFER PIXEL TYPE": "MONO16",
        "BUFFER FRAMEBYTES": 2048 * 2048 * 2,
    }.__getitem__
    adapter.entries.side_effect = {
        "BINNING": {"1x1": 1},
        "IMAGE PIXEL TYPE": {"MONO8": 1, "MONO16": 2},
        "TRIGGER SOURCE": {"INTERNAL": 1, "EXTERNAL": 2},
    }.__getitem__
    adapter.prop.return_value = SimpleNamespace(writable=True, min=0, max=10, step=0.000001)
    monkeypatch.setattr(hamamatsu, "get_dev_by_serial", lambda *_: HamamatsuDevice(adapter))
    cam = HamamatsuCamera("camera", "303083", pixel_size_um={"x": 6.5, "y": 6.5})
    return cam, adapter


def test_generated_names_do_not_replace_area_camera_properties() -> None:
    names = [feature.attr for feature in FEATURES]
    assert len(names) == len(set(names))
    assert set(names).isdisjoint(dir(AreaCamera))


def test_exposure_and_second_trigger_delay_write_dcam_seconds(camera) -> None:
    cam, adapter = camera
    cam.exposure_time_ms = 2.5
    cam.output_trigger_2_delay_ms = 1.5

    assert adapter.set.call_args_list == [
        call("EXPOSURE TIME", pytest.approx(0.0025)),
        call("OUTPUT TRIGGER DELAY[1]", pytest.approx(0.0015)),
    ]


def test_roi_programs_offsets_and_size_with_subarray_disabled(camera) -> None:
    cam, adapter = camera
    cam.update_roi(AreaROI(x=124, y=200, w=256, h=512))
    first, *geometry, last = [write.args for write in adapter.set.call_args_list]
    assert first == ("SUBARRAY MODE", "OFF")
    assert last == ("SUBARRAY MODE", "ON")
    assert dict(geometry) == {"SUBARRAY HPOS": 124, "SUBARRAY VPOS": 200, "SUBARRAY HSIZE": 256, "SUBARRAY VSIZE": 512}


def test_layout_change_releases_buffer_before_retry(camera) -> None:
    cam, adapter = camera
    cam.allocate_buffer()
    adapter.set.side_effect = [DCAMError("dcamprop_setgetvalue", DCAMERR.NOTSTABLE), "MONO8"]

    cam.pixel_format = "MONO8"

    adapter.assert_has_calls(
        [call.set("IMAGE PIXEL TYPE", "MONO8"), call.release(), call.set("IMAGE PIXEL TYPE", "MONO8")]
    )


def test_finite_capture_refuses_an_overwritten_plane(camera) -> None:
    cam, adapter = camera
    cam.BUFFER_SIZE_MB = 16  # two slots
    adapter.transferinfo.return_value = (0, 3)  # frame 2 has overwritten plane 0
    adapter.copyframe.side_effect = lambda slot, *_: DCAMBUF_FRAME(framestamp=(2, 1)[slot])

    cam.start(frame_count=3, trigger_mode=TriggerMode.OFF)
    with pytest.raises(RuntimeError, match="overwritten"):
        cam.grab_frame_owned()
    adapter.stop.assert_called_once_with()


@pytest.mark.parametrize("last_stamp", [15, 16], ids=["complete", "missing-plane"])
def test_finite_capture_follows_camera_stamps_after_the_first_frame(camera, last_stamp) -> None:
    cam, adapter = camera
    adapter.transferinfo.return_value = (1, 2)
    adapter.copyframe.side_effect = lambda slot, *_: DCAMBUF_FRAME(framestamp=(14, last_stamp)[slot])

    cam.start(frame_count=2, trigger_mode=TriggerMode.OFF)
    cam.grab_frame_owned()
    adapter.stop.assert_not_called()
    if last_stamp == 16:
        with pytest.raises(RuntimeError, match="missed"):
            cam.grab_frame_owned()
    else:
        cam.grab_frame_owned()
    adapter.stop.assert_called_once_with()


async def test_failed_failsafe_stop_can_be_retried(camera) -> None:
    cam, adapter = camera
    cam.start(trigger_mode=TriggerMode.OFF)
    adapter.stop.side_effect = [DCAMError("dcamcap_stop", DCAMERR.BUSY), None]
    controller = cam.make_controller()
    try:
        failed = await controller.execute("stop")
        assert failed.error is not None
        assert "BUSY" in describe_chain(failed.error)
        assert (await controller.execute("stop")).is_ok
        assert (await controller.execute("stop")).is_ok
        assert adapter.stop.call_count == 2
    finally:
        await controller.close()


def test_dispose_closes_the_handle_even_if_capture_will_not_stop(camera) -> None:
    cam, adapter = camera
    cam.start(trigger_mode=TriggerMode.OFF)
    adapter.stop.side_effect = DCAMError("dcamcap_stop", DCAMERR.BUSY)

    with pytest.raises(DCAMError, match="BUSY"):
        cam.dispose()
    adapter.close.assert_called_once_with()
    adapter.release.assert_not_called()
    cam.dispose()
    adapter.stop.assert_called_once_with()


async def test_controller_reads_every_property(fake_dcam) -> None:
    """Read the generated and base properties through rigup, then close the DCAM handle."""
    controller = HamamatsuCamera(device_id="camera", serial="303083").make_controller()
    try:
        open_index = fake_dcam.open_index
        assert open_index == 0
        assert isinstance(controller, AreaCameraController)
        assert {prop.name for prop in fake_dcam.props.values()} == BASE_MAPPED | {feature.node for feature in FEATURES}
        results = await controller.get_props()
        assert not results.errors
        assert {feature.attr for feature in FEATURES} <= results.ok.keys()
        assert results.ok["sensor_mode"].value == "AREA"
        assert results.ok["timing_readout_time_ms"].value == pytest.approx(24.994, abs=0.001)
    finally:
        await controller.close()
    assert fake_dcam.open_index is None
