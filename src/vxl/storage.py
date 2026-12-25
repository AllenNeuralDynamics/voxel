"""Estimate disk space for the cameras participating in an acquisition."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Self

from pydantic import Field
from vxlib.domain.storage import (
    ImageLocation,
    LocalLocation,
    LocationRole,
    LocationStatus,
    ObjectLocation,
    RemoteTarget,
    StorageSpec,
    StoreAddress,
)
from vxlib.schema import FrozenModel

from vxl.devices.base import DeviceId

if TYPE_CHECKING:
    from vxl.devices.camera.base import CameraSizing


class StorageSpace(FrozenModel):
    """Uncompressed image bytes and peak disk space needed by cameras writing to the same disk on the same host.
    Direct object-store writes have no local disk and report -1 for free bytes."""

    host: str
    disk: str | None
    cameras: list[DeviceId]
    raw_bytes: int = Field(ge=0)
    needed_bytes: int = Field(ge=0)
    free_bytes: int

    @property
    def fits(self) -> bool:
        """Unknown capacity passes the preflight check. A false result means a measured disk has too little space."""
        return self.free_bytes < 0 or self.needed_bytes <= self.free_bytes

    @classmethod
    def of(cls, sizings: Mapping[DeviceId, "CameraSizing"]) -> list[Self]:
        groups: dict[tuple[str, str | None], list[DeviceId]] = {}
        for camera, sizing in sizings.items():
            groups.setdefault((sizing.host, sizing.disk), []).append(camera)
        return [
            cls(
                host=host,
                disk=disk,
                cameras=cameras,
                raw_bytes=sum(sizings[camera].raw_bytes for camera in cameras),
                needed_bytes=sum(sizings[camera].needed_bytes for camera in cameras),
                free_bytes=sizings[cameras[0]].free_bytes,
            )
            for (host, disk), cameras in groups.items()
        ]


__all__ = [
    "ImageLocation",
    "LocalLocation",
    "LocationRole",
    "LocationStatus",
    "ObjectLocation",
    "RemoteTarget",
    "StorageSpace",
    "StorageSpec",
    "StoreAddress",
]
