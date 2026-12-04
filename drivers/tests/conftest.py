"""Fixtures for the driver tests."""

import pytest
from dcam_fake import FakeDcamLib
from vxl_drivers.cameras.dcam import hamamatsu
from vxl_drivers.cameras.dcam.sdk import dcam, dcamapi


@pytest.fixture
def fake_dcam(monkeypatch: pytest.MonkeyPatch) -> FakeDcamLib:
    """Replace the DCAM-API runtime with ``dcam_fake.FakeDcamLib`` (one ORCA-Flash4.0 V3, S/N 303083) and reset
    the per-process DCAM state, so the Hamamatsu driver runs without hardware."""
    lib = FakeDcamLib()
    monkeypatch.setattr(dcamapi, "load_library", lambda _path=None: lib)
    monkeypatch.setattr(dcam, "_sdk", None)

    def singleton(dcamapi_dll: str | None = None) -> list[dict[str, str]]:
        dcam.load(dcamapi_dll)
        return dcam.enumerate_devices()

    monkeypatch.setattr(hamamatsu, "get_dcam_singleton", singleton)
    return lib
