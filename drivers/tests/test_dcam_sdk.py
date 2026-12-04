"""Hardware-free tests for the DCAM-API binding (sdk/dcamapi.py) and adapter (sdk/dcam.py), against the fake
runtime in dcam_fake.py."""

import ctypes

import numpy as np
import pytest
from dcam_fake import pattern
from vxl_drivers.cameras.dcam.sdk import dcam, dcamapi


# ---- binding ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("struct", "size"),
    [
        # sizes from dcamapi4.h (#pragma pack(8), 64-bit)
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
    assert struct().__getattribute__(struct._fields_[0][0]) == size  # first member carries the size


def test_struct_offsets():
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
    assert dcamapi.err_name(dcamapi.DCAMERR.TIMEOUT) == "TIMEOUT"
    assert dcamapi.err_name(-1) == "0xFFFFFFFF"


def test_default_library(monkeypatch):
    monkeypatch.delenv(dcamapi.ENV_DLL, raising=False)
    assert dcamapi.default_library() in ("dcamapi.dll", "/usr/local/lib/libdcamapi.so")
    monkeypatch.setenv(dcamapi.ENV_DLL, r"C:\x\dcamapi.dll")
    assert dcamapi.default_library() == r"C:\x\dcamapi.dll"


def test_load_library_declares_every_prototype(monkeypatch):
    class Fn:
        pass

    class Lib:
        def __getattr__(self, name):
            fn = Fn()
            setattr(self, name, fn)
            return fn

    lib = Lib()
    monkeypatch.setattr(dcamapi.C, "WinDLL", lambda _path: lib, raising=False)
    monkeypatch.setattr(dcamapi.C, "CDLL", lambda _path: lib)
    assert dcamapi.load_library("x") is lib
    for name, argtypes in dcamapi.PROTOTYPES.items():
        fn = getattr(lib, name)
        assert fn.argtypes == argtypes
        assert fn.restype is dcamapi.i32


def test_dcam_error_message():
    e = dcam.DCAMError("dcamcap_start", dcamapi.DCAMERR.NOTREADY)
    assert e.name == "NOTREADY"
    assert "0x80000103" in str(e)
    assert "dcamcap_start" in str(e)
    assert isinstance(e, RuntimeError)


# ---- SDK init and enumeration ----------------------------------------------------------
def test_load_once_and_enumerate(fake_dcam):
    s = dcam.load()
    assert dcam.load() is s
    assert dcam.sdk() is s
    assert fake_dcam.calls.count("init") == 1
    assert s.device_count == 1
    (info,) = dcam.enumerate_devices()
    assert info["serial"] == "303083"
    assert info["model"] == "C13440-20CU"
    assert info["bus"] == "USB3"
    assert info["camera_seriesname"] == "ORCA-Flash4.0 V3"
    assert info["index"] == "0"


def test_init_failure_raises(fake_dcam, monkeypatch):
    monkeypatch.setattr(fake_dcam, "dcamapi_init", lambda _p: dcamapi.DCAMERR.NODRIVER)
    with pytest.raises(dcam.DCAMError, match="NODRIVER"):
        dcam.load()


def test_parse_serial():
    assert dcam.parse_serial("S/N: 303083") == "303083"
    assert dcam.parse_serial("303083") == "303083"
    assert dcam.parse_serial(None) == ""


# ---- properties ------------------------------------------------------------------------
@pytest.fixture
def cam(fake_dcam):
    c = dcam.Dcam(0)
    yield c
    c.close()
    assert fake_dcam.open_index is None


def test_discovery_includes_array_elements(cam):
    assert len(cam.ids) == 94  # as on the camera
    assert cam.ids["OUTPUT TRIGGER SOURCE[2]"] == 0x1C0110 + 2 * 0x100
    assert cam.names[0x1F0110] == "EXPOSURE TIME"


def test_prop_attributes(cam):
    p = cam.prop("EXPOSURE TIME")
    assert p.type == "real"
    assert p.unit == "s"
    assert p.readable
    assert p.writable
    assert p.writable_busy
    assert p.min == pytest.approx(0.001003669)
    b = cam.prop("BINNING")
    assert b.type == "mode"
    assert b.writable
    assert not b.writable_busy
    assert not cam.prop("SENSOR TEMPERATURE").writable


def test_unknown_property(cam):
    with pytest.raises(dcam.DCAMError, match="INVALIDPROPERTYID"):
        cam.prop("NOT A PROPERTY")
    assert cam.prop_id(0x1F0110) == 0x1F0110


def test_typed_get(cam):
    assert cam.get("SENSOR MODE") == "AREA"
    assert cam.get("SUBARRAY HSIZE") == 2048
    assert isinstance(cam.get("SUBARRAY HSIZE"), int)
    assert cam.get("EXPOSURE TIME") == pytest.approx(0.01)
    assert cam.get("INTENSITY LUT PAGE") == "1"  # a mode without value texts reads its number


def test_entries_in_order(cam):
    assert list(cam.entries("TRIGGER SOURCE")) == ["INTERNAL", "EXTERNAL", "SOFTWARE", "MASTER PULSE"]
    assert cam.entries("BINNING") == {"1x1": 1, "2x2": 2, "4x4": 4}
    assert cam.text("BINNING", 3) is None


def test_set_mode_by_text_and_number(cam):
    assert cam.set("TRIGGER SOURCE", "SOFTWARE") == "SOFTWARE"
    assert cam.set("TRIGGER SOURCE", 2) == "EXTERNAL"
    with pytest.raises(dcam.DCAMError, match="INVALIDVALUE"):
        cam.set("TRIGGER SOURCE", "BOGUS")


def test_set_returns_kept_value(cam):
    assert cam.set("EXPOSURE TIME", 0.0020000123) == pytest.approx(0.00200001, abs=1e-12)
    assert cam.set("SUBARRAY HSIZE", 1024) == 1024
    with pytest.raises(dcam.DCAMError, match="INVALIDPARAM"):
        cam.set("SUBARRAY HSIZE", 1023)  # off-step values are refused, not rounded
    with pytest.raises(dcam.DCAMError, match="NOTWRITABLE"):
        cam.set("SENSOR TEMPERATURE", 0)


def test_string_info(cam):
    assert cam.string_info("MODEL") == "C13440-20CU"
    assert cam.string_info(dcamapi.IDSTR.BUS) == "USB3"


# ---- buffers, capture, wait ------------------------------------------------------------
def test_capture_cycle(cam, fake_dcam):
    cam.alloc(4)
    assert cam.status() == dcamapi.CAPSTATUS.READY
    cam.start()
    assert cam.status() == dcamapi.CAPSTATUS.BUSY
    assert cam.transferinfo() == (-1, 0)
    fake_dcam.produce(6)
    assert cam.transferinfo() == (1, 6)
    assert cam.lockframe(1).framestamp == 5
    assert cam.lockframe(-1).framestamp == 5
    cam.stop()
    cam.release()
    assert fake_dcam.calls[-4:] == ["alloc 4", "start", "stop", "release"]


def test_stop_waits_until_not_busy(cam, fake_dcam):
    """dcamcap_stop returns while DCAM is still BUSY; buffer calls fail until it settles (measured)."""
    cam.alloc(2)
    cam.start()
    fake_dcam.produce(1)
    fake_dcam.busy_polls_after_stop = 3
    cam.stop()
    assert cam.lockframe(0).framestamp == 0  # would be BUSY without the settle loop


def test_wait_timeout_abort_and_events(cam):
    with pytest.raises(dcam.DCAMError, match="INVALIDWAITHANDLE"):
        cam.wait(dcamapi.WAITEVENT.FRAMEREADY, 10)  # no capture started yet
    cam.alloc(2)
    cam.start()
    assert cam.wait(dcamapi.WAITEVENT.FRAMEREADY, 10) == dcamapi.WAITEVENT.FRAMEREADY
    cam.set("TRIGGER SOURCE", "SOFTWARE")
    with pytest.raises(dcam.DCAMError) as e:
        cam.wait(dcamapi.WAITEVENT.FRAMEREADY, 10)
    assert e.value.code == dcamapi.DCAMERR.TIMEOUT
    cam.abort_wait()
    with pytest.raises(dcam.DCAMError) as e:
        cam.wait(dcamapi.WAITEVENT.FRAMEREADY, 10)
    assert e.value.code == dcamapi.DCAMERR.ABORT
    cam.fire_trigger()
    assert cam.transferinfo()[1] == 2
    cam.stop()


def test_copyframe_into_caller_buffer(cam, fake_dcam):
    cam.alloc(2)
    cam.start()
    fake_dcam.produce(3)
    out = np.zeros((2048, 2048), np.uint16)
    f = cam.copyframe(0, out.ctypes.data, out.strides[0], 2048, 2048)
    assert f.framestamp == 2
    np.testing.assert_array_equal(out, pattern(2, 2048, 2048))
    cam.stop()


def test_close_idempotent(fake_dcam):
    c = dcam.Dcam(0)
    c.alloc(2)
    c.start()
    c.close()
    c.close()
    assert fake_dcam.calls.count("close") == 1


@pytest.mark.usefixtures("fake_dcam")
def test_open_bad_index():
    with pytest.raises(dcam.DCAMError, match="INVALIDCAMERA"):
        dcam.Dcam(5)
