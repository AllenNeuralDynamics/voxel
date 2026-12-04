"""Fixtures for the driver tests."""

import pytest
import vxl_drivers.serial as transport
from ibeam_fake import FakeIBeam, FakeIBeamSerial


@pytest.fixture
def ibeam(monkeypatch: pytest.MonkeyPatch) -> FakeIBeam:
    """A fake iBeam smart on COM14 (as found on the bench: laser on, both channels enabled, 2 mW on channel 2);
    ``ibeam.port`` is the last opened fake port."""
    laser = FakeIBeam()

    def open_port(port: str, **_kw: object) -> FakeIBeamSerial:
        if port != "COM14":
            raise OSError(f"could not open port {port}")
        laser.port = FakeIBeamSerial(laser, port)
        return laser.port

    monkeypatch.setattr(transport.serial, "Serial", open_port)
    return laser
