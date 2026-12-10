"""What area and line cameras share: the sensor, triggers, stream and capture states, pixel formats."""

import asyncio
import logging
from collections.abc import Mapping
from enum import StrEnum
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Literal

import boto3
import botocore.session
from botocore.config import Config
from cloudpathlib import S3Client, S3Path
from ome_zarr_writer import Local, Storage
from pydantic import BaseModel
from rigup.device import Device, DeviceController
from rigup.interface import StreamTier, query
from vxlib.dtype import Dtype
from vxlib.imaging.writer import WriterSizing
from vxlib.s3 import AnonymousCredentials, ProfileCredentials
from vxlib.schema import FrozenModel
from vxlib.vector import IVec2D, Transform, Vec2D

from vxl.live import ValidBits
from vxl.settings import MachineSettings
from vxl.storage import StorageSpec
from vxl.system import System

log = logging.getLogger(__name__)


class IntRange(BaseModel):
    min: int
    max: int
    step: int = 1


class CameraSensor(FrozenModel):
    """Full sensor dimensions and the physical pitch of an unbinned pixel."""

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


_QUICK_S3 = Config(connect_timeout=5, read_timeout=10, retries={"total_max_attempts": 2})
"""S3 limits for a storage check: a store that does not answer fails in about 10 s, where the defaults wait about 5
minutes. The writer keeps its own client and the defaults, so a short break in the network does not fail a run."""


@lru_cache
def _quick_client(endpoint: str | None, profile: str | None, *, anonymous: bool) -> S3Client:
    """A client with :data:`_QUICK_S3` for 1 store, made once."""
    session = botocore.session.get_session()
    session.set_default_client_config(_QUICK_S3)
    return S3Client(
        endpoint_url=endpoint,
        boto3_session=boto3.Session(botocore_session=session, profile_name=profile),
        no_sign_request=anonymous,
    )


def _quick_target(storage: Storage) -> Path | S3Path:
    """Where ``storage`` writes, reached with :data:`_QUICK_S3` when it is in an S3 store."""
    if isinstance(storage, Local):
        return storage.target
    credentials = storage.store.credentials
    profile = credentials.name if isinstance(credentials, ProfileCredentials) else None
    anonymous = isinstance(credentials, AnonymousCredentials)
    return S3Path(str(storage.target), client=_quick_client(storage.store.endpoint, profile, anonymous=anonymous))


class Camera(Device):
    """Common device type for area and line cameras."""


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
        self._system = system if system is not None else System(MachineSettings.load())

    @query()
    async def check_writable(self, storage: StorageSpec) -> str | None:
        """Prove write access to ``storage`` on this node with a marker that is written and removed. Return why the
        destination is unreachable or not writable, or ``None`` when it is writable. An answer, not an error: the
        instrument checks again in the background, and each failure would log a traceback. It runs on a worker
        thread, not the camera's, and an S3 store that does not answer fails in about 10 s."""

        def _check() -> str | None:
            try:
                root = _quick_target(self._system.resolve_storage(storage))
                root.mkdir(parents=True, exist_ok=True)
                marker = root / f".voxel_write_check-{self.device.id}"
                marker.write_text(self.device.id)
                marker.unlink(missing_ok=True)
            except Exception as error:  # any failure means this node cannot write there
                return str(error) or type(error).__name__
            return None

        return await asyncio.to_thread(_check)

    @query()
    async def folder_exists(self, storage: StorageSpec, folder: PurePosixPath) -> bool:
        """Whether ``folder`` is already in ``storage`` as this node reaches it: in its own store, or in the remote
        bucket with its keys. Like :meth:`check_writable`, on a worker thread and with the short S3 limits."""
        return await asyncio.to_thread(_quick_target(self._system.resolve_storage(storage, folder)).exists)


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
