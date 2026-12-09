"""DCAM frame ring: frames DCAM captures into its own buffer (``dcambuf_alloc``), read in capture order.

DCAM writes frame k of a capture into buffer frame ``k % slots`` and overwrites old frames when the ring
is full; there is no queue to hand slots back. ``pop()`` therefore tracks the oldest unread frame itself
(``r``) against DCAM's count of captured frames (``nFrameCount``) and copies that frame straight into the
caller's array (``dcambuf_copyframe``, one copy; MONO12 is unpacked from ``dcambuf_lockframe``).

The ring tracks two kinds of frame loss:

* ``overflow``: frames DCAM overwrote before ``pop()`` reached them (the consumer fell behind). A frame
  whose slot DCAM reused by the end of the copy is discarded and counted here too.
* ``missed``: frames lost before DCAM. Each frame carries the camera's frame counter (``framestamp``,
  produced by the imaging device on the ORCA-Flash4.0 V3); a counter that runs ahead of DCAM's own frame
  index means the camera produced frames DCAM never received. The counter does not always start at 0: on
  about one start in three the camera runs ~0.45 s (14 frames at 40 fps) before DCAM receives its first
  frame, which then carries framestamp 14. Those start-up frames are not part of the capture, so the
  offset is taken from the first frame read (``stamp0`` = its framestamp minus its DCAM index) and only
  gaps after it count as missed.

Raw buffer formats (``BUFFER PIXEL TYPE``):
  MONO16, MONO8  copied as is
  MONO12         2 px in 3 bytes, p0 = b0<<4 | b1&0xF, p1 = b2<<4 | b1>>4 (verified on the camera: the
                 other byte orders give values ~770 +- 760 with neighbouring pixels 1500 apart on a dark frame)
"""

from __future__ import annotations

import ctypes as C
import time
from typing import TYPE_CHECKING

import numpy as np

from .dcam import DCAMError
from .dcamapi import DCAMERR, WAITEVENT

if TYPE_CHECKING:
    from collections.abc import Callable

    from .dcam import Dcam

try:
    import numba
except ImportError:  # pragma: no cover - exercised when numba is absent
    numba = None

WAIT_SLICE_S = 0.1  # longest single dcamwait; pop() rechecks the capture state between waits


def unpack_mono12_numpy(src: np.ndarray, dst: np.ndarray) -> None:
    """Unpack MONO12 rows (``src``: uint8 (h, rowbytes)) into ``dst`` (uint16 (h, w), w even)."""
    w = dst.shape[1]
    b = src[:, : w * 3 // 2].reshape(dst.shape[0], w // 2, 3).astype(np.uint16)
    dst[:, 0::2] = (b[..., 0] << 4) | (b[..., 1] & 0xF)
    dst[:, 1::2] = (b[..., 2] << 4) | (b[..., 1] >> 4)


if numba is not None:

    @numba.njit(parallel=True, nogil=True, cache=True)
    def _unpack_mono12_numba(src: np.ndarray, dst: np.ndarray) -> None:  # pragma: no cover - numba
        h, w = dst.shape
        for y in numba.prange(h):
            for x in range(0, w, 2):
                s = x * 3 // 2
                b0 = np.uint16(src[y, s])
                b1 = np.uint16(src[y, s + 1])
                b2 = np.uint16(src[y, s + 2])
                dst[y, x] = (b0 << 4) | (b1 & 0xF)
                dst[y, x + 1] = (b2 << 4) | (b1 >> 4)


def unpack_mono12(src: np.ndarray, dst: np.ndarray, threads: int = 4) -> None:
    """MONO12 -> uint16 with numba when installed (thread count capped: its workers spin between calls),
    else numpy."""
    if numba is None:
        unpack_mono12_numpy(src, dst)
        return
    numba.set_num_threads(max(1, min(int(threads), numba.config.NUMBA_NUM_THREADS)))
    _unpack_mono12_numba(src, dst)


class FrameRing:
    """``slots`` DCAM buffer frames, read in capture order by ``pop``."""

    def __init__(self, cam: Dcam, slots: int, unpack_threads: int = 4):
        self._cam = cam
        self.slots = int(slots)
        self.unpack_threads = int(unpack_threads)
        self.allocated = False
        self.pixel_type = "MONO16"
        self.reset()

    def alloc(self) -> None:
        """Allocate the DCAM buffer (capture stopped). The frame geometry is fixed until ``release``."""
        if not self.allocated:
            self._cam.alloc(self.slots)
            self.allocated = True

    def release(self) -> None:
        if self.allocated:
            self._cam.release()
            self.allocated = False

    def reset(self, pixel_type: str | None = None) -> None:
        """Zero the counters for a new capture (DCAM restarts its frame count at ``dcamcap_start``)."""
        if pixel_type is not None:
            self.pixel_type = pixel_type
        self.r = 0  # frames consumed: read or counted lost (DCAM index of the next frame to read)
        self.captured = 0  # DCAM's nFrameCount at the last check
        self.overflow = 0
        self.missed = 0
        self.last_framestamp = -1
        self.last_timestamp = 0.0
        self.stamp0: int | None = None  # framestamp minus DCAM index of the first frame read

    def backlog(self) -> int:
        return max(0, min(self.captured - self.r, self.slots))

    def poll(self) -> int:
        """Refresh and return DCAM's count of captured frames."""
        self.captured = self._cam.transferinfo()[1]
        return self.captured

    def pop(self, out: np.ndarray, timeout_s: float, is_running: Callable[[], bool]) -> int:
        """Copy the oldest unread frame into ``out`` (its frame shape and dtype) and return its framestamp."""
        deadline = time.perf_counter() + timeout_s
        while True:
            n = self.poll()
            if self.r < n:
                # Once the ring fills, n - slots is the oldest frame DCAM still holds.
                index = max(self.r, n - self.slots)
                self.overflow += index - self.r
                self.r = index
                stamp, ts = self._copy(index % self.slots, out)
                captured = self.poll()
                self.r = index + 1
                if index >= captured - self.slots:
                    if self.stamp0 is None:
                        self.stamp0 = stamp - index
                    self.missed = max(self.missed, stamp - self.stamp0 - index)
                    self.last_framestamp = stamp
                    self.last_timestamp = ts
                    return stamp
                self.overflow += 1  # DCAM reused the slot during the copy.
            if not is_running():
                raise RuntimeError("Hamamatsu capture stopped")
            left = deadline - time.perf_counter()
            if left <= 0:
                raise TimeoutError(f"No frame from Hamamatsu camera within {timeout_s * 1000:.0f} ms")
            if self.r < self.captured:
                continue
            try:
                self._cam.wait(WAITEVENT.FRAMEREADY | WAITEVENT.STOPPED, max(1, int(min(left, WAIT_SLICE_S) * 1000)))
            except DCAMError as e:
                if e.code not in (DCAMERR.TIMEOUT, DCAMERR.ABORT, DCAMERR.LOSTFRAME, DCAMERR.MISSINGFRAME_TROUBLE):
                    raise

    def _copy(self, slot: int, out: np.ndarray) -> tuple[int, float]:
        h, w = out.shape
        if self.pixel_type == "MONO12":
            # On the ORCA-Flash4.0 V3, lockframe requires a DCAM-allocated ring and reuses one staging buffer.
            f = self._cam.lockframe(slot)
            if (f.height, f.width) != (h, w):
                raise RuntimeError(f"camera frame {f.width}x{f.height} does not match destination {w}x{h}")
            src = np.ctypeslib.as_array((C.c_uint8 * (f.rowbytes * h)).from_address(f.buf)).reshape(h, f.rowbytes)
            unpack_mono12(src, out, self.unpack_threads)
        else:
            f = self._cam.copyframe(slot, out.ctypes.data, out.strides[0], w, h)
        return int(f.framestamp), f.timestamp.sec + f.timestamp.microsec * 1e-6
