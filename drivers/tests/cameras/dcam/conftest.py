"""Fixtures for the Hamamatsu DCAM tests."""

from inspect import unwrap

import pytest
from vxl_drivers.cameras.dcam import hamamatsu
from vxl_drivers.cameras.dcam.sdk import dcam, dcamapi

from .fake_runtime import FakeDcamLib


@pytest.fixture
def fake_dcam(monkeypatch: pytest.MonkeyPatch) -> FakeDcamLib:
    """Run discovery and property reads against the ORCA snapshot with fresh process state."""
    lib = FakeDcamLib()
    monkeypatch.setattr(dcamapi, "load_library", lambda _path=None: lib)
    monkeypatch.setattr(dcam, "_sdk", None)
    monkeypatch.setattr(hamamatsu, "get_dcam_singleton", unwrap(hamamatsu.get_dcam_singleton))
    return lib
