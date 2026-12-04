"""Fixtures shared by the driver tests."""

import pytest
import vxl_drivers.serial as transport
from dc4100_fake import FakeBus, FakeDC4100
from vxl_drivers.leds.dc4100 import box


@pytest.fixture
def dc4100_bus(monkeypatch: pytest.MonkeyPatch) -> FakeBus:
    """Fake serial ports with one fake DC4104 on COM13 (USB serial TL8CB9I1A, label serial M00959046); pyserial's
    ``Serial`` and ``list_ports.comports`` are replaced, so the real SerialTransport and protocol code run."""
    bus = FakeBus()
    bus.add("COM13", FakeDC4100())
    monkeypatch.setattr(transport.serial, "Serial", bus.open)
    monkeypatch.setattr(box.list_ports, "comports", bus.comports)
    return bus


@pytest.fixture
def dc4100(dc4100_bus: FakeBus) -> FakeDC4100:
    """The fake DC4104 on COM13."""
    return dc4100_bus.units["COM13"]
