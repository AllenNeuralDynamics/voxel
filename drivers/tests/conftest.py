"""Shared fixtures of the vxl-drivers tests."""

import pytest
from tsp01b_fake import FakeTLTSPB
from vxl_drivers.temperature_sensors.tsp01b import TLTSPB


@pytest.fixture
def tsp_dll() -> FakeTLTSPB:
    """A fake TLTSPB_64.dll with one TSP01B (S/N M01221847): a probe in TH1, TH2 empty, server not running."""
    return FakeTLTSPB()


@pytest.fixture
def tsp_lib(tsp_dll: FakeTLTSPB) -> TLTSPB:
    """The real TSP01B binding over the fake library and its fake thorFrameServer."""
    return TLTSPB(lib=tsp_dll, pipe_up=tsp_dll.server.pipe_up, launch=tsp_dll.server.launch)
