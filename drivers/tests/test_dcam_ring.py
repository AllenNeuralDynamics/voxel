"""Hardware-free tests for the Hamamatsu driver's frame ring (sdk/ring.py): capture-order reads, exact drop
accounting (overflow from DCAM's frame count, missed from the camera's framestamp), torn-frame detection,
pixel formats and the MONO12 unpack. The fake runtime in dcam_fake.py plays DCAM and the camera."""

import numpy as np
import pytest
from dcam_fake import pack_mono12, pattern
from vxl_drivers.cameras.dcam.sdk import dcam
from vxl_drivers.cameras.dcam.sdk import ring as ring_mod
from vxl_drivers.cameras.dcam.sdk.dcamapi import DCAMERR
from vxl_drivers.cameras.dcam.sdk.ring import FrameRing, unpack_mono12, unpack_mono12_numpy

H = W = 2048


@pytest.fixture
def cam(fake_dcam):
    fake_dcam.frames_per_wait = 0  # the test plays the camera with produce()
    c = dcam.Dcam(0)
    yield c
    c.close()


def make(cam, slots=4, pixel_type="MONO16"):
    ring = FrameRing(cam, slots, unpack_threads=1)
    ring.alloc()
    ring.reset(pixel_type)
    cam.start()
    return ring


def pop(ring, dtype: type[np.unsignedinteger] = np.uint16, shape=(H, W), timeout=0.05, running=True):
    out = np.zeros(shape, dtype)
    stamp = ring.pop(out, timeout, lambda: running)
    return stamp, out


def test_reads_in_capture_order(cam, fake_dcam):
    ring = make(cam)
    fake_dcam.produce(3)
    for i in range(3):
        stamp, out = pop(ring)
        assert stamp == i
        np.testing.assert_array_equal(out, pattern(i, H, W))
    assert ring.r == 3
    assert ring.overflow == ring.missed == 0
    assert ring.last_timestamp == 1002.0


def test_waits_for_frames(cam, fake_dcam):
    ring = make(cam)
    fake_dcam.frames_per_wait = 1
    fake_dcam.p("TRIGGER SOURCE").value = 1  # INTERNAL: each dcamwait produces a frame
    assert [pop(ring)[0] for _ in range(5)] == [0, 1, 2, 3, 4]


def test_overflow_counted_when_consumer_falls_behind(cam, fake_dcam):
    ring = make(cam, slots=4)
    fake_dcam.produce(10)  # 6 frames overwritten, and frame 6's slot is next to be refilled
    stamp, _ = pop(ring)
    assert stamp == 7  # the oldest frame whose slot the camera is not about to refill
    assert ring.overflow == 7
    assert ring.r == 8
    assert [pop(ring)[0] for _ in range(2)] == [8, 9]
    assert ring.r + ring.backlog() == fake_dcam.count  # every captured frame is read, queued or counted lost


def test_full_ring_without_overwrite_is_not_overflow(cam, fake_dcam):
    ring = make(cam, slots=4)
    fake_dcam.produce(3)
    assert ring.poll() == 3
    assert ring.backlog() == 3
    assert [pop(ring)[0] for _ in range(3)] == [0, 1, 2]
    assert ring.overflow == 0


def test_frame_overwritten_during_copy_is_discarded(cam, fake_dcam):
    ring = make(cam, slots=4)
    fake_dcam.produce(1)
    calls = []

    def overwrite():
        if not calls:
            calls.append(1)
            fake_dcam.produce(4)  # the camera wraps around onto the slot being copied

    fake_dcam.on_copy = overwrite
    stamp, _ = pop(ring)
    assert ring.overflow >= 1
    assert stamp > 0


def test_missed_frames_from_framestamp_gaps(cam, fake_dcam):
    ring = make(cam, slots=8)
    fake_dcam.produce(2)
    fake_dcam.produce(2, skip=3)  # 3 frames never reached DCAM
    fake_dcam.produce(1, skip=1)
    stamps = [pop(ring)[0] for _ in range(5)]
    assert stamps == [0, 1, 5, 6, 8]
    assert ring.missed == 4
    assert ring.overflow == 0


def test_missed_baseline_from_first_frame(cam, fake_dcam):
    """The framestamp offset is read from the first frame, so a counter that does not start at 0 (the camera
    sometimes runs ~14 frames before DCAM receives one) does not count as missed frames."""
    ring = make(cam, slots=8)
    fake_dcam.stamp = 100
    fake_dcam.produce(3)
    assert [pop(ring)[0] for _ in range(3)] == [100, 101, 102]
    assert ring.missed == 0


def test_offset_from_first_read_frame_after_overflow(cam, fake_dcam):
    """When the ring overflowed before the first read, the offset comes from the first frame read (its stamp
    minus its DCAM index); later gaps still count as missed."""
    ring = make(cam, slots=4)
    fake_dcam.stamp = 14
    fake_dcam.produce(10)
    assert pop(ring)[0] == 21
    assert ring.overflow == 7
    assert ring.stamp0 == 14
    assert ring.missed == 0
    fake_dcam.produce(1, skip=2)
    assert [pop(ring)[0] for _ in range(3)] == [22, 23, 26]
    assert ring.missed == 2


def test_overflow_and_missed_together(cam, fake_dcam):
    ring = make(cam, slots=4)
    fake_dcam.produce(2)
    pop(ring)
    fake_dcam.produce(6, skip=2)
    while ring.r < fake_dcam.count:
        pop(ring)
    assert ring.missed == 2
    assert ring.overflow == 4  # frames 1..4 of DCAM's count were overwritten
    assert fake_dcam.stamp == ring.r + ring.missed


def test_timeout_without_frames(cam):
    ring = make(cam)
    with pytest.raises(TimeoutError):
        pop(ring, timeout=0.01)


def test_stopped_capture_raises(cam):
    ring = make(cam)
    with pytest.raises(RuntimeError, match="stopped"):
        pop(ring, running=False)


@pytest.mark.parametrize("code", [DCAMERR.ABORT, DCAMERR.LOSTFRAME, DCAMERR.MISSINGFRAME_TROUBLE])
def test_benign_wait_errors_retry(cam, fake_dcam, code):
    ring = make(cam)
    fake_dcam.wait_error = code
    with pytest.raises(TimeoutError):
        pop(ring, timeout=0.01)


def test_fatal_wait_error_raises(cam, fake_dcam):
    ring = make(cam)
    fake_dcam.wait_error = DCAMERR.NOCONNECTION
    with pytest.raises(dcam.DCAMError, match="NOCONNECTION"):
        pop(ring)


def test_mono8_copied(cam, fake_dcam):
    cam.set("IMAGE PIXEL TYPE", "MONO8")
    ring = make(cam, pixel_type="MONO8")
    fake_dcam.produce(1)
    _, out = pop(ring, dtype=np.uint8)
    np.testing.assert_array_equal(out, (pattern(0, H, W) & 0xFF).astype(np.uint8))


def test_mono12_unpacked(cam, fake_dcam):
    cam.set("IMAGE PIXEL TYPE", "MONO12")
    ring = make(cam, pixel_type="MONO12")
    fake_dcam.produce(2)
    pop(ring)
    stamp, out = pop(ring)
    assert stamp == 1
    np.testing.assert_array_equal(out, pattern(1, H, W))


def test_mono12_geometry_mismatch_raises(cam, fake_dcam):
    cam.set("IMAGE PIXEL TYPE", "MONO12")
    ring = make(cam, pixel_type="MONO12")
    fake_dcam.produce(1)
    with pytest.raises(RuntimeError, match="does not match"):
        pop(ring, shape=(1024, 2048))


def test_alloc_release_idempotent(cam, fake_dcam):
    ring = FrameRing(cam, 3)
    ring.alloc()
    ring.alloc()
    assert fake_dcam.calls.count("alloc 3") == 1
    ring.release()
    ring.release()
    assert fake_dcam.calls.count("release") == 1
    assert not ring.allocated


@pytest.mark.parametrize("use_numba", [True, False])
def test_unpack_mono12_matches_reference(monkeypatch, use_numba):
    if use_numba:
        pytest.importorskip("numba")
    else:
        monkeypatch.setattr(ring_mod, "numba", None)
    img = np.random.default_rng(0).integers(0, 4096, (6, 40), dtype=np.uint16)
    packed = pack_mono12(img)
    padded = np.zeros((6, packed.shape[1] + 4), np.uint8)  # rowbytes larger than the pixel data
    padded[:, : packed.shape[1]] = packed
    out = np.zeros_like(img)
    unpack_mono12(padded, out, threads=2)
    np.testing.assert_array_equal(out, img)


def test_unpack_layout_bit_positions():
    # p0 = b0<<4 | b1&0xF, p1 = b2<<4 | b1>>4
    out = np.zeros((1, 2), np.uint16)
    unpack_mono12_numpy(np.array([[0xAB, 0xCD, 0xEF]], np.uint8), out)
    assert out.tolist() == [[0xABD, 0xEFC]]
