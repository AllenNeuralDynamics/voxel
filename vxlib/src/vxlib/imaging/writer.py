"""A camera writes a sequence of 2D frames. Axis 0 indexes frames and the image transform locates each
pixel in space."""

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Any, Literal, Self

import numpy as np
from pydantic import BaseModel, Field, model_validator

from vxlib.dtype import Dtype
from vxlib.schema import FrozenModel
from vxlib.vector import IVec2D, Transform

type WhenFull = Literal["wait", "drop"]
"""What a writer does with a new batch when every buffer is busy: ``wait`` for one, or ``drop`` the whole batch."""


class FrameRange(FrozenModel):
    """The frames from ``first`` to ``last`` of an image, both included."""

    first: int = Field(ge=0)
    last: int = Field(ge=0)

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        if self.last < self.first:
            raise ValueError(f"last ({self.last}) must not come before first ({self.first})")
        return self

    @property
    def count(self) -> int:
        return self.last - self.first + 1


class WriterProgress(FrozenModel):
    """Frame counts for the open image. Dropped frames are excluded from collected, and flushed frames
    are a subset of collected. All counts are zero between images."""

    collected: int = Field(default=0, ge=0)
    flushed: int = Field(default=0, ge=0)
    dropped: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        if not self.flushed <= self.collected <= self.total - self.dropped:
            raise ValueError(
                f"flushed ({self.flushed}) <= collected ({self.collected}) <= total ({self.total}) - dropped "
                f"({self.dropped})"
            )
        return self


class WriterSizing(FrozenModel):
    """What writing the images of a run takes: their bytes without compression, the most they fill the disk of
    their target at once, and RAM for batch buffers: the bytes of the largest buffer, the fewest buffers the writer
    needs, and the budget it may use."""

    raw_bytes: int = Field(ge=0)
    needed_bytes: int = Field(ge=0)
    buffer_bytes: int = Field(gt=0)
    min_buffers: int = Field(gt=0)
    ram_budget_bytes: int = Field(ge=0)

    @property
    def memory_fits(self) -> bool:
        return self.ram_budget_bytes // self.buffer_bytes >= self.min_buffers


class FrameLease:
    """Borrow a collected frame for reading. Use its array only while the lease is open.
    Copy it before closing if the pixels must outlive the lease. Closing lets the writer
    reuse the buffer and is safe from any thread, including repeated calls.
    """

    def __init__(self, array: np.ndarray, release: Callable[[], None]) -> None:
        self._array = array.view()
        self._array.flags.writeable = False
        self._release: Callable[[], None] | None = release
        self._lock = threading.Lock()

    @property
    def array(self) -> np.ndarray:
        """The frame, read-only. Raise ``RuntimeError`` once the lease is closed."""
        with self._lock:
            if self._release is None:
                raise RuntimeError("frame lease is closed")
            return self._array

    def close(self) -> None:
        with self._lock:
            release, self._release = self._release, None
        if release is not None:
            release()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class ImageWriter[S: BaseModel, T](ABC):
    """A camera opens one image at a time. Close the image to finish its writes while keeping reusable
    buffers. Release the writer when the camera no longer needs those buffers."""

    @abstractmethod
    def open_image(
        self,
        target: T,
        size: IVec2D,
        dtype: Dtype,
        transform: Transform,
        settings: S,
        ram_bytes: int,
        when_full: WhenFull = "wait",
        attributes: Mapping[str, Any] | None = None,
    ) -> T:
        """Return the resolved image location. Frame count comes from the transform. Raise ValueError when
        the frame size differs from its rows and columns. The writer uses ram_bytes for automatic buffer
        sizing. Additional attributes belong to this image's metadata."""

    @abstractmethod
    def sizing_for(
        self, target: T, images: Sequence[tuple[Transform, Dtype]], settings: S, ram_bytes: int
    ) -> WriterSizing:
        """What writing ``images`` 1 after another at ``target`` with ``settings`` would take, within ``ram_bytes``.
        ``needed_bytes`` depends on how the writer writes at ``target``; memory is for the image with the largest
        batch buffer. Free memory and free disk space now are not counted: they can change before the images open.
        Raise ``ValueError`` when ``images`` is empty."""

    @property
    @abstractmethod
    def batch_frames(self) -> int:
        """How many frames fill 1 buffer: a step scan pauses after each such batch."""

    @property
    @abstractmethod
    def ready_for_batch(self) -> bool:
        """Whether a free buffer can take the next batch now, without waiting."""

    @abstractmethod
    def new_frame(self) -> AbstractContextManager[np.ndarray]:
        """Fill the destination inside the block. A clean exit advances to the next frame.
        If the caller raises inside the block, the frame index stays put. Under the drop
        policy the destination can be scratch space for an entire discarded batch.
        """

    @abstractmethod
    def latest_frame(self) -> FrameLease | None:
        """The last frame, lent read-only; ``None`` when it was dropped or none has come yet."""

    @property
    @abstractmethod
    def dropped(self) -> list[FrameRange]:
        """The frames of the open image dropped so far, or none when no image is open."""

    @property
    @abstractmethod
    def progress(self) -> WriterProgress:
        """How far the open image is, or all zeros when none is open."""

    @abstractmethod
    def close_image(self) -> None:
        """Write what is left of the open image and close it. The buffers stay for the next image."""

    @abstractmethod
    def release(self) -> None:
        """Close any open image and free the buffers."""
