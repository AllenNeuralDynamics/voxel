"""The kind of a failed storage write check, which picks what the instrument says to do."""

from pathlib import Path

import pytest
from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import ClientError, ConnectTimeoutError
from vxlib.domain.machine import MachineSettings

from vxl.devices.camera.area import AreaCameraController
from vxl.devices.camera.base import WriteFailure, WriteFailureKind
from vxl.devices.camera.simulated.simulated import SimulatedCamera
from vxl.machine import Machine
from vxl.storage import StorageSpec


def _refused(code: str) -> S3UploadFailedError:
    """The error boto raises for an upload that the store refuses with ``code``, during the store's own error."""
    upload = S3UploadFailedError("Failed to upload marker to scans/marker")
    upload.__context__ = ClientError({"Error": {"Code": code, "Message": code}}, "PutObject")
    return upload


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (ConnectTimeoutError(endpoint_url="http://10.0.0.1/scans"), WriteFailureKind.NO_ANSWER),
        (_refused("AccessDenied"), WriteFailureKind.ACCESS_DENIED),
        (_refused("NoSuchBucket"), WriteFailureKind.NO_BUCKET),
        (PermissionError(13, "Permission denied", "/data"), WriteFailureKind.NO_FOLDER),
        (_refused("SlowDown"), WriteFailureKind.OTHER),
    ],
    ids=["no answer", "access denied", "no bucket", "no folder", "other"],
)
async def test_a_failed_write_check_has_the_kind_of_the_first_error_in_its_chain_that_says_one(
    error: Exception, kind: WriteFailureKind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = AreaCameraController(SimulatedCamera("camera"), machine=Machine(MachineSettings(store=tmp_path)))

    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(Path, "mkdir", fail)  # the check's first step in the store

    failure = (await camera.execute("check_writable", StorageSpec())).unwrap()

    assert isinstance(failure, WriteFailure)
    assert failure.kind is kind
    assert failure.cause[0].type == type(error).__name__
