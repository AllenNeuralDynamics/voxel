"""Capture order, drop accounting, and pixel decoding at the DCAM frame ring."""

from itertools import count
from unittest.mock import Mock

import numpy as np
import pytest
from vxl_drivers.cameras.dcam.sdk import ring as ring_mod
from vxl_drivers.cameras.dcam.sdk.dcam import Dcam, DCAMError
from vxl_drivers.cameras.dcam.sdk.dcamapi import DCAM_TIMESTAMP, DCAMBUF_FRAME, DCAMERR
from vxl_drivers.cameras.dcam.sdk.ring import FrameRing


@pytest.fixture
def cam():
    return Mock(spec_set=Dcam)


@pytest.fixture
def ring(cam):
    return FrameRing(cam, slots=4, unpack_threads=1)


@pytest.fixture
def out():
    return np.empty((2, 2), np.uint16)


@pytest.mark.parametrize(
    ("transfers", "slot_stamps", "expected", "lost"),
    [
        pytest.param(4, [0, 1, 2, 3], [0, 1, 2, 3], 0, id="exactly-full"),
        pytest.param(10, [8, 9, 6, 7], [6, 7, 8, 9], 6, id="overrun"),
    ],
)
def test_reads_every_retained_frame(cam, ring, transfers, slot_stamps, expected, lost):
    out = np.empty((2, 8), np.uint16)[:, :3]

    def copyframe(slot, address, rowbytes, width, height):
        assert (address, rowbytes, width, height) == (out.ctypes.data, 16, 3, 2)
        return DCAMBUF_FRAME(
            framestamp=slot_stamps[slot], timestamp=DCAM_TIMESTAMP(sec=slot_stamps[slot], microsec=250000)
        )

    cam.transferinfo.return_value = ((transfers - 1) % 4, transfers)
    cam.copyframe.side_effect = copyframe
    for stamp in expected:
        assert ring.pop(out, 1, lambda: False) == stamp
        assert ring.last_timestamp == stamp + 0.25
    assert ring.overflow == lost
    assert ring.missed == ring.backlog() == 0


def test_retries_overwrite_during_copy(cam, ring, out):
    # Copy starts at frame 0. By the time it finishes, frame 4 has replaced it in slot 0.
    cam.transferinfo.side_effect = [(0, 1), (0, 5), (0, 5), (0, 5)]
    slot_stamps = [4, 1, 2, 3]
    cam.copyframe.side_effect = lambda slot, *_: DCAMBUF_FRAME(framestamp=slot_stamps[slot])
    assert ring.pop(out, 1, lambda: True) == 1
    assert ring.overflow == 1
    assert ring.missed == 0


def test_repeated_overwrite_respects_deadline(cam, ring, out, monkeypatch):
    clock = Mock()
    clock.perf_counter.side_effect = count()
    monkeypatch.setattr(ring_mod, "time", clock)
    cam.transferinfo.side_effect = [(0, 1), (0, 5), (0, 5), (0, 9), (0, 9), (0, 13)]
    cam.copyframe.return_value = DCAMBUF_FRAME()
    with pytest.raises(TimeoutError):
        ring.pop(out, 2, lambda: True)


def test_framestamp_gap_after_initial_overrun(cam, ring, out):
    # DCAM indices 6..9 survived. The camera counter started at 100 and later skipped two stamps.
    cam.transferinfo.return_value = (1, 10)
    slot_stamps = [110, 111, 106, 107]
    cam.copyframe.side_effect = lambda slot, *_: DCAMBUF_FRAME(framestamp=slot_stamps[slot])
    assert ring.pop(out, 1, lambda: False) == 106
    assert ring.missed == 0
    assert [ring.pop(out, 1, lambda: False) for _ in range(3)] == [107, 110, 111]
    assert ring.missed == 2
    assert ring.overflow == 6


@pytest.mark.parametrize("code", [DCAMERR.TIMEOUT, DCAMERR.ABORT, DCAMERR.LOSTFRAME, DCAMERR.MISSINGFRAME_TROUBLE])
def test_transient_wait_error_repolls(cam, ring, out, code):
    cam.transferinfo.side_effect = [(-1, 0), (0, 1), (0, 1)]
    cam.wait.side_effect = DCAMError("dcamwait_start", code)
    cam.copyframe.return_value = DCAMBUF_FRAME(framestamp=12)
    assert ring.pop(out, 1, lambda: True) == 12
    cam.wait.assert_called_once()


def test_fatal_wait_error_propagates(cam, ring, out):
    cam.transferinfo.return_value = (-1, 0)
    cam.wait.side_effect = DCAMError("dcamwait_start", DCAMERR.NOCONNECTION)
    with pytest.raises(DCAMError, match="NOCONNECTION"):
        ring.pop(out, 1, lambda: True)


def test_empty_ring_reports_timeout_or_stopped_capture(cam, ring, out):
    cam.transferinfo.return_value = (-1, 0)
    with pytest.raises(TimeoutError):
        ring.pop(out, 0, lambda: True)
    with pytest.raises(RuntimeError, match="stopped"):
        ring.pop(out, 1, lambda: False)
    cam.wait.assert_not_called()


@pytest.mark.parametrize("backend", ["numpy", "numba"])
def test_mono12_nibbles_and_row_padding(cam, ring, out, monkeypatch, backend):
    if backend == "numba":
        pytest.importorskip("numba")
    else:
        monkeypatch.setattr(ring_mod, "numba", None)
    packed = np.array([[0xAB, 0xCD, 0xEF, 0x77], [0x01, 0xF2, 0x34, 0x88]], np.uint8)
    cam.lockframe.return_value = DCAMBUF_FRAME(buf=packed.ctypes.data, rowbytes=4, width=2, height=2, framestamp=21)
    cam.transferinfo.return_value = (0, 1)
    ring.reset("MONO12")
    assert ring.pop(out, 1, lambda: False) == 21
    np.testing.assert_array_equal(out, [[0xABD, 0xEFC], [0x012, 0x34F]])


def test_mono12_rejects_destination_with_wrong_shape(cam, ring, out):
    cam.lockframe.return_value = DCAMBUF_FRAME(width=4, height=2)
    cam.transferinfo.return_value = (0, 1)
    ring.reset("MONO12")
    with pytest.raises(RuntimeError, match="does not match"):
        ring.pop(out, 1, lambda: False)
