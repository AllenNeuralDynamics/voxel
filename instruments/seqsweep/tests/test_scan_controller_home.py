"""``read_is_home``: whether both axes are within the home tolerance of home."""

import asyncio

import pytest
from seqsweep.devices.scan_controller.simulated import SimulatedScanController
from seqsweep.seqsweep import SeqSweep

from .support import make_config, make_rig


def _controller() -> SimulatedScanController:
    return SimulatedScanController("acs", move_velocity_mm_s=50, home_mm=(10.0, 20.0), home_tolerance_mm=0.1)


def test_the_stage_is_at_home_where_it_starts():
    assert _controller().read_is_home() is True


@pytest.mark.parametrize(("x", "y"), [(10.05, 20.0), (10.0, 19.95), (10.09, 20.09)])
def test_the_stage_is_at_home_within_the_tolerance_on_each_axis(x: float, y: float):
    controller = _controller()
    controller.move_abs(x, y)
    assert controller.read_is_home() is True


@pytest.mark.parametrize(("x", "y"), [(10.5, 20.0), (10.0, 19.0), (50.0, 50.0)])
def test_the_stage_is_not_at_home_beyond_the_tolerance_on_either_axis(x: float, y: float):
    controller = _controller()
    controller.move_abs(x, y)
    assert controller.read_is_home() is False


def test_the_handle_reads_it_from_the_controller():
    async def check() -> tuple[bool, bool]:
        seqsweep = SeqSweep(make_config(make_rig()))
        await seqsweep._hal.open()
        try:
            scan_controller = seqsweep._hal.scan_controller
            at_home = await scan_controller.read_is_home()
            await scan_controller.move_abs(50.0, 50.0)
            return at_home, await scan_controller.read_is_home()
        finally:
            await seqsweep._hal.close()

    assert asyncio.run(check()) == (True, False)
