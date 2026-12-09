"""Check the DCAM 4 header declarations and the adapter's native call boundaries."""

import ctypes
from unittest.mock import Mock

import numpy as np
import pytest
from vxl_drivers.cameras.dcam.sdk import dcam, dcamapi


@pytest.mark.parametrize(
    ("struct", "size"),
    [
        # dcamapi4.h uses #pragma pack(8) on 64-bit platforms.
        (dcamapi.DCAMAPI_INIT, 32),
        (dcamapi.DCAMDEV_OPEN, 16),
        (dcamapi.DCAMDEV_STRING, 24),
        (dcamapi.DCAMPROP_ATTR, 88),
        (dcamapi.DCAMPROP_VALUETEXT, 32),
        (dcamapi.DCAMBUF_ATTACH, 24),
        (dcamapi.DCAMCAP_TRANSFERINFO, 16),
        (dcamapi.DCAMBUF_FRAME, 64),
        (dcamapi.DCAMWAIT_OPEN, 24),
        (dcamapi.DCAMWAIT_START, 16),
    ],
)
def test_struct_sizes_match_header(struct, size):
    assert ctypes.sizeof(struct) == size
    assert ctypes.c_int32.from_buffer(struct()).value == size


def test_struct_offsets_match_header():
    assert dcamapi.DCAMPROP_ATTR.valuemin.offset == 32
    assert dcamapi.DCAMPROP_ATTR.iPropStep_Element.offset == 84
    assert dcamapi.DCAMBUF_FRAME.buf.offset == 16
    assert dcamapi.DCAMBUF_FRAME.timestamp.offset == 48
    assert dcamapi.DCAMBUF_FRAME.framestamp.offset == 56


def test_error_codes_are_signed_int32():
    assert ctypes.c_int32(0x80000101).value == dcamapi.DCAMERR.BUSY
    assert ctypes.c_int32(0x80000106).value == dcamapi.DCAMERR.TIMEOUT
    assert ctypes.c_int32(0x80000104).value == dcamapi.DCAMERR.NOTSTABLE
    assert ctypes.c_int32(0x8000082B).value == dcamapi.DCAMERR.INVALIDSUBARRAY


def test_library_declares_native_pointer_arguments(monkeypatch):
    lib = Mock()
    loader = Mock(return_value=lib)
    monkeypatch.setattr(ctypes, "WinDLL", loader, raising=False)
    monkeypatch.setattr(ctypes, "CDLL", loader)

    dcamapi.load_library("runtime")
    assert lib.dcambuf_copyframe.argtypes == [ctypes.c_void_p, ctypes.POINTER(dcamapi.DCAMBUF_FRAME)]
    assert lib.dcambuf_copyframe.restype is ctypes.c_int32
    assert lib.dcamprop_setgetvalue.argtypes == [
        ctypes.c_void_p,
        ctypes.c_int32,
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_int32,
    ]
    assert lib.dcamprop_setgetvalue.restype is ctypes.c_int32


def test_failed_init_can_be_retried_and_success_is_cached(monkeypatch):
    lib = Mock()
    lib.dcamapi_init.side_effect = [dcamapi.DCAMERR.NODRIVER, dcamapi.DCAMERR.SUCCESS]
    monkeypatch.setattr(dcamapi, "load_library", lambda _path: lib)
    monkeypatch.setattr(dcam, "_sdk", None)

    with pytest.raises(dcam.DCAMError, match="dcamapi_init failed: NODRIVER"):
        dcam.load()
    initialized = dcam.load()
    assert dcam.load() is initialized
    assert lib.dcamapi_init.call_count == 2


@pytest.fixture
def native(monkeypatch):
    """Supply the native calls for opening a camera with no discovered properties."""

    def open_device(param):
        ctypes.cast(param, ctypes.POINTER(dcamapi.DCAMDEV_OPEN)).contents.hdcam = 1
        return dcamapi.DCAMERR.SUCCESS

    lib = Mock()
    lib.dcamdev_open.side_effect = open_device
    lib.dcamprop_getnextid.return_value = dcamapi.DCAMERR.NOPROPERTY
    monkeypatch.setattr(dcam, "_sdk", dcam.SDK(lib=lib, device_count=1))
    return lib


def test_discovery_uses_array_count_and_element_stride(native):
    names = {
        0x1C0110: b"OUTPUT TRIGGER SOURCE[0]",
        0x1C0210: b"OUTPUT TRIGGER SOURCE[1]",
        0x1C0310: b"OUTPUT TRIGGER SOURCE[2]",
    }

    def next_id(_handle, param, _option):
        prop_id = ctypes.cast(param, ctypes.POINTER(ctypes.c_int32)).contents
        if prop_id.value:
            return dcamapi.DCAMERR.NOPROPERTY
        prop_id.value = 0x1C0110
        return dcamapi.DCAMERR.SUCCESS

    def get_name(_handle, prop_id, buf, _size):
        buf.value = names[prop_id]
        return dcamapi.DCAMERR.SUCCESS

    def get_attr(_handle, param):
        attr = ctypes.cast(param, ctypes.POINTER(dcamapi.DCAMPROP_ATTR)).contents
        attr.iProp_ArrayBase = 0x1C0110
        attr.iProp_NumberOfElement = 0x1C0010
        attr.iPropStep_Element = 0x100
        return dcamapi.DCAMERR.SUCCESS

    def get_count(_handle, prop_id, param):
        assert prop_id == 0x1C0010
        ctypes.cast(param, ctypes.POINTER(ctypes.c_double)).contents.value = 3
        return dcamapi.DCAMERR.SUCCESS

    native.dcamprop_getnextid.side_effect = next_id
    native.dcamprop_getname.side_effect = get_name
    native.dcamprop_getattr.side_effect = get_attr
    native.dcamprop_getvalue.side_effect = get_count

    cam = dcam.Dcam(0)
    assert cam.ids == {name.decode(): prop_id for prop_id, name in names.items()}


def test_set_returns_exposure_kept_by_camera(native):
    def real_property(_handle, param):
        ctypes.cast(param, ctypes.POINTER(dcamapi.DCAMPROP_ATTR)).contents.attribute = 3  # DCAMPROP_TYPE_REAL
        return dcamapi.DCAMERR.SUCCESS

    def set_exposure(_handle, prop_id, param, _option):
        value = ctypes.cast(param, ctypes.POINTER(ctypes.c_double)).contents
        assert prop_id == 0x1F0110
        assert value.value == 0.0020000123
        value.value = 0.00200001
        return dcamapi.DCAMERR.SUCCESS

    native.dcamprop_getattr.side_effect = real_property
    native.dcamprop_setgetvalue.side_effect = set_exposure
    assert dcam.Dcam(0).set(0x1F0110, 0.0020000123) == 0.00200001


def test_copyframe_passes_pointer_and_padded_stride(native):
    dst = np.zeros((2, 8), np.uint16)[:, :3]

    def copy_frame(_handle, param):
        frame = ctypes.cast(param, ctypes.POINTER(dcamapi.DCAMBUF_FRAME)).contents
        assert frame.iFrame == 5
        assert frame.buf == dst.ctypes.data
        assert (frame.width, frame.height, frame.rowbytes) == (3, 2, 16)
        frame.framestamp = 17
        return dcamapi.DCAMERR.SUCCESS

    native.dcambuf_copyframe.side_effect = copy_frame
    height, width = dst.shape
    frame = dcam.Dcam(0).copyframe(5, dst.ctypes.data, dst.strides[0], width, height)
    assert frame.framestamp == 17


def test_stop_polls_until_ready(native):
    statuses = iter([dcamapi.CAPSTATUS.BUSY, dcamapi.CAPSTATUS.BUSY, dcamapi.CAPSTATUS.READY])

    def get_status(handle, param):
        native.dcamcap_stop.assert_called_once_with(handle)
        ctypes.cast(param, ctypes.POINTER(ctypes.c_int32)).contents.value = next(statuses)
        return dcamapi.DCAMERR.SUCCESS

    native.dcamcap_stop.return_value = dcamapi.DCAMERR.SUCCESS
    native.dcamcap_status.side_effect = get_status
    dcam.Dcam(0).stop()
    assert native.dcamcap_status.call_count == 3


def test_stop_reports_a_busy_camera_at_the_deadline_and_can_be_retried(native):
    statuses = iter([dcamapi.CAPSTATUS.BUSY, dcamapi.CAPSTATUS.READY])

    def get_status(_handle, param):
        param._obj.value = next(statuses)
        return dcamapi.DCAMERR.SUCCESS

    native.dcamcap_stop.side_effect = [dcamapi.DCAMERR.SUCCESS, dcamapi.DCAMERR.NOTBUSY]
    native.dcamcap_status.side_effect = get_status
    camera = dcam.Dcam(0)
    with pytest.raises(TimeoutError, match="BUSY"):
        camera.stop(settle_s=0)
    camera.stop(settle_s=0)
