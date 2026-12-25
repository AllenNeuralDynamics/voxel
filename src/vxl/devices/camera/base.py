"""What area and line cameras share: the sensor, triggers, stream and capture states, pixel formats."""

import asyncio
import logging
from collections.abc import Mapping
from enum import StrEnum
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Literal

import boto3
import botocore.exceptions
import botocore.session
from botocore.config import Config
from cloudpathlib import S3Client, S3Path
from ome_zarr_writer import DirectS3, Local, StagedS3, Storage
from pydantic import BaseModel
from rigup.device import Device, DeviceController
from rigup.interface import StreamTier, query
from vxlib.domain.machine import MachineSettings
from vxlib.imaging import Dtype, Transform
from vxlib.issues import ErrorInfo, Failure, error_causes, error_chain
from vxlib.s3 import AnonymousCredentials, EnvCredentials, ProfileCredentials, S3Store
from vxlib.schema import FrozenModel
from vxlib.vector import IVec2D, Vec2D
from vxlib.writer import WriterSizing

from vxl.live import ValidBits
from vxl.machine import Machine
from vxl.storage import ImageLocation, LocalLocation, LocationRole, ObjectLocation, StorageSpec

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
    tell its own from an earlier one; ``failure`` says why it failed."""

    batch: int = 0
    state: CaptureState = CaptureState.IDLE
    failure: Failure | None = None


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


def resolve_storage(machine: Machine, spec: StorageSpec, subpath: PurePosixPath | None = None) -> Storage:
    """Where a writer on ``machine`` writes for ``spec``: the machine's store for local output, and its scratch root
    for staged uploads. A remote destination carries its store's address, which the instrument adds; the machine gives
    only the keys. Raise ``ValueError`` for a remote destination without its address."""
    relpath = subpath or PurePosixPath()
    if (remote := spec.remote) is None:
        return Local(target=machine.store / relpath)
    if remote.address is None:
        raise ValueError(f"The target in store '{remote.store}' has no address: the instrument adds it first")
    credentials = machine.settings.store_credentials.get(remote.store, EnvCredentials())
    store = S3Store(endpoint=remote.address.endpoint, region=remote.address.region, credentials=credentials)
    target = S3Path(f"s3://{remote.root}") / relpath.as_posix()
    if remote.stage:
        return StagedS3(scratch=machine.scratch / relpath, target=target, store=store)
    return DirectS3(target=target, store=store)


def describe_image_location(machine: Machine, spec: StorageSpec, target: Path | S3Path) -> ImageLocation:
    """The location of an image that a writer on ``machine`` writes at ``target``, for the acquisition record."""
    if spec.remote is None:
        if not isinstance(target, Path):
            raise TypeError(f"local storage resolved to a non-local target: {target}")
        return LocalLocation(
            role=LocationRole.DESTINATION, computer_id=machine.settings.id, host=machine.hostname(), path=str(target)
        )
    if not isinstance(target, S3Path):
        raise TypeError(f"object storage resolved to a non-object target: {target}")
    return ObjectLocation(
        role=LocationRole.DESTINATION,
        host=machine.hostname(),
        store=spec.remote.store,
        bucket=target.bucket,
        key=target.key,
    )


class WriteFailureKind(StrEnum):
    """Why a camera's computer cannot write to the storage, which says what to do about it."""

    NO_ANSWER = "no_answer"
    """The store does not answer: the network, or the store's address, is wrong."""
    ACCESS_DENIED = "access_denied"
    """The store refuses the keys of the camera's computer, or the computer has none."""
    NO_BUCKET = "no_bucket"
    """The store has no bucket by the name at the start of the root."""
    NO_FOLDER = "no_folder"
    """The computer's own storage folder is missing, or Voxel may not write to it."""
    OTHER = "other"


class WriteFailure(FrozenModel):
    """Why a camera's computer cannot write to the storage: its kind, and the chain of the error."""

    kind: WriteFailureKind
    cause: tuple[ErrorInfo, ...]


_ACCESS_CODES = frozenset({"AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch", "403"})
"""The codes of an S3 store that refuses the keys."""


def _write_failure(error: Exception) -> WriteFailure:
    """The failure of a write check: its kind comes from the first error of the chain that has one, because boto
    raises its own error for an upload that the store refuses, during the store's own."""
    kinds = (_write_failure_kind(each) for each in error_causes(error))
    kind = next((kind for kind in kinds if kind is not WriteFailureKind.OTHER), WriteFailureKind.OTHER)
    return WriteFailure(kind=kind, cause=error_chain(error))


def _write_failure_kind(error: BaseException) -> WriteFailureKind:
    match error:
        case botocore.exceptions.ConnectionError() | botocore.exceptions.HTTPClientError():
            return WriteFailureKind.NO_ANSWER
        case botocore.exceptions.NoCredentialsError():
            return WriteFailureKind.ACCESS_DENIED
        case botocore.exceptions.ClientError() if (code := error.response.get("Error", {}).get("Code")) is not None:
            if code == "NoSuchBucket":
                return WriteFailureKind.NO_BUCKET
            return WriteFailureKind.ACCESS_DENIED if code in _ACCESS_CODES else WriteFailureKind.OTHER
        case PermissionError() | FileNotFoundError() | NotADirectoryError():
            return WriteFailureKind.NO_FOLDER
        case _:
            return WriteFailureKind.OTHER


class Camera(Device):
    """Common device type for area and line cameras."""


class CameraController[D: Camera](DeviceController[D]):
    """Runs a camera on its node. Every camera has what it needs to write what it captures: its node's storage."""

    def __init__(
        self,
        device: D,
        *,
        streaming: Mapping[StreamTier, float] | None = None,
        machine: Machine | None = None,
    ):
        super().__init__(device, streaming=streaming)
        self._machine = machine if machine is not None else Machine(MachineSettings.load())

    @query()
    async def check_writable(self, storage: StorageSpec) -> WriteFailure | None:
        """Prove write access to ``storage`` on this node with a marker that is written and removed. Return why the
        destination is unreachable or not writable, or ``None`` when it is writable. An answer, not an error: the
        instrument checks again in the background, and each failure would log a traceback. It runs on a worker
        thread, not the camera's, and an S3 store that does not answer fails in about 10 s."""

        def _check() -> WriteFailure | None:
            try:
                root = _quick_target(resolve_storage(self._machine, storage))
                root.mkdir(parents=True, exist_ok=True)
                marker = root / f".voxel_write_check-{self.device.id}"
                marker.write_text(self.device.id)
                marker.unlink(missing_ok=True)
            except Exception as error:  # any failure means this node cannot write there
                return _write_failure(error)
            return None

        return await asyncio.to_thread(_check)

    @query()
    async def folder_exists(self, storage: StorageSpec, folder: PurePosixPath) -> bool:
        """Whether ``folder`` is already in ``storage`` as this node reaches it: in its own store, or in the remote
        bucket with its keys. Like :meth:`check_writable`, on a worker thread and with the short S3 limits."""
        return await asyncio.to_thread(_quick_target(resolve_storage(self._machine, storage, folder)).exists)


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
    "WriteFailure",
    "WriteFailureKind",
    "describe_image_location",
    "resolve_storage",
]
