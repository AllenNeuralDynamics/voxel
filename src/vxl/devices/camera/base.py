"""What area and line cameras share: the sensor, triggers, stream and capture states, pixel formats."""

import logging
from collections.abc import Mapping
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel
from rigup.device import Device, DeviceController
from rigup.interface import StreamTier, query
from vxlib.dtype import Dtype
from vxlib.imaging.writer import WriterSizing
from vxlib.schema import FrozenModel
from vxlib.vector import IVec2D, Transform, Vec2D

from vxl.live import ValidBits
from vxl.storage import StorageSpec
from vxl.system import System, remote_store_fingerprint

log = logging.getLogger(__name__)


class IntRange(BaseModel):
    """Integer range with min, max, and step."""

    min: int
    max: int
    step: int = 1


class CameraSensor(FrozenModel):
    """The size of a camera's sensor, and of 1 pixel on it."""

    pixel_um: Vec2D
    size_px: IVec2D


class TriggerMode(StrEnum):
    OFF = "off"
    ON = "on"


class TriggerPolarity(StrEnum):
    RISING_EDGE = "rising"
    FALLING_EDGE = "falling"


class StreamInfo(FrozenModel):
    frame_index: int
    input_buffer_size: int
    output_buffer_size: int
    dropped_frames: int
    frame_rate_fps: float
    data_rate_mbs: float
    payload_mbs: float | None = None


PixelFormat = Literal["MONO8", "MONO10", "MONO12", "MONO14", "MONO16"]

PIXEL_FMT_TO_DTYPE: dict[PixelFormat, Dtype] = {
    "MONO8": Dtype.UINT8,
    "MONO10": Dtype.UINT16,
    "MONO12": Dtype.UINT16,
    "MONO14": Dtype.UINT16,
    "MONO16": Dtype.UINT16,
}


PIXEL_FMT_TO_VALID_BITS: dict[PixelFormat, ValidBits] = {
    "MONO8": 8,
    "MONO10": 10,
    "MONO12": 12,
    "MONO14": 14,
    "MONO16": 16,
}


class ImageSpec(FrozenModel):
    """1 image that a camera will write: its frames and where each pixel sits, in ``pixel_format`` or the camera's
    own when it is None."""

    transform: Transform
    pixel_format: PixelFormat | None = None


class CameraSizing(WriterSizing):
    """What writing a run's images takes on 1 camera, and the disk of its computer that they fill. ``disk`` is None
    and ``free_bytes`` -1 when they fill no disk, as when writing straight to an object store."""

    host: str
    disk: str | None
    free_bytes: int


BINNING_OPTIONS = [1, 2, 4, 8]


class CaptureState(StrEnum):
    IDLE = "IDLE"
    COLLECTING = "COLLECTING"
    DONE = "DONE"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"


class CaptureStatus(FrozenModel):
    """Where the camera's latest batch or image close is. ``batch`` counts up by 1 at each one started, so a wait can
    tell its own from an earlier one; ``error`` says why it failed."""

    batch: int = 0
    state: CaptureState = CaptureState.IDLE
    error: str | None = None


class CameraMode(StrEnum):
    IDLE = "IDLE"
    PREVIEW = "PREVIEW"
    ACQUISITION = "ACQUISITION"


class Camera(Device):
    """A camera. Area and line cameras inherit from it. It holds nothing yet: what they share moves here once the
    line camera is built."""


class CameraController[D: Camera](DeviceController[D]):
    """Runs a camera on its node. Every camera has what it needs to write what it captures: its node's storage."""

    def __init__(
        self,
        device: D,
        *,
        streaming: Mapping[StreamTier, float] | None = None,
        system: System | None = None,
    ):
        super().__init__(device, streaming=streaming)
        self._system = system if system is not None else System()

    @query()
    async def check_writable(self, storage: StorageSpec) -> None:
        """Prove write access to ``storage`` on this node with a marker that is written and removed: the acquisition
        preflight, so a run stops before any stage motion or capture. Raise with the reason when the destination is
        unreachable or not writable."""

        def _check() -> None:
            root = self._system.resolve_storage(storage).target
            root.mkdir(parents=True, exist_ok=True)
            marker = root / f".voxel_write_check-{self.device.id}"
            marker.write_text(self.device.id)
            marker.unlink(missing_ok=True)

        await self._run(_check)

    @query()
    def remote_stores(self) -> dict[str, str]:
        """Return configured object-store names and non-secret connection fingerprints for this camera's host."""
        return {name: remote_store_fingerprint(remote.connection) for name, remote in self._system.remotes.items()}


__all__ = [
    "BINNING_OPTIONS",
    "PIXEL_FMT_TO_DTYPE",
    "PIXEL_FMT_TO_VALID_BITS",
    "Camera",
    "CameraController",
    "CameraMode",
    "CameraSensor",
    "CameraSizing",
    "CaptureState",
    "CaptureStatus",
    "ImageSpec",
    "IntRange",
    "PixelFormat",
    "StreamInfo",
    "TriggerMode",
    "TriggerPolarity",
]
