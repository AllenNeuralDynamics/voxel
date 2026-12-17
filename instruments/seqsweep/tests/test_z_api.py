"""The Z stage calls a GUI can make through SeqSweep (and so through the RPC): speed and absolute moves."""

import asyncio

import pytest
from seqsweep.seqsweep import SeqSweep

from .support import make_config, make_rig


def _run(coro_fn):
    async def main():
        seqsweep = SeqSweep(make_config(make_rig()))
        await seqsweep.open()
        try:
            return await coro_fn(seqsweep)
        finally:
            await seqsweep.close()

    return asyncio.run(main())


def test_the_z_speed_can_be_set_and_read_back():
    async def check(seqsweep: SeqSweep):
        taken = await seqsweep.z_set_velocity(2.5)
        return taken, await seqsweep.z_velocity()

    assert _run(check) == (2.5, 2.5)


def test_a_bad_z_speed_is_refused():
    async def check(seqsweep: SeqSweep):
        await seqsweep.z_set_velocity(0.0)

    with pytest.raises(RuntimeError, match="velocity_mm_s must be positive"):
        _run(check)


def test_z_moves_to_an_absolute_position():
    async def check(seqsweep: SeqSweep):
        await seqsweep.z_move_abs(5000.0)
        await seqsweep._hal.z_stage.await_movement()
        return await seqsweep._hal.z_stage.position_um.get()

    assert _run(check) == pytest.approx(5000.0)


def test_a_z_move_with_a_speed_keeps_that_speed():
    async def check(seqsweep: SeqSweep):
        await seqsweep.z_move_abs(5000.0, velocity_mm_s=4.0)
        return await seqsweep.z_velocity()

    assert _run(check) == 4.0


def test_a_z_move_outside_the_limits_is_refused():
    async def check(seqsweep: SeqSweep):
        await seqsweep.z_move_abs(100.0)  # the limits start at 3000 um

    with pytest.raises(RuntimeError, match="outside the limits"):  # the device error, re-raised by rigup
        _run(check)


def test_z_cannot_be_moved_or_retuned_while_a_scan_or_shutdown_is_busy():
    async def check(seqsweep: SeqSweep):
        seqsweep._scan_task = asyncio.create_task(asyncio.sleep(5))  # a scan in progress
        try:
            with pytest.raises(RuntimeError, match="busy"):
                await seqsweep.z_move_abs(5000.0)
            with pytest.raises(RuntimeError, match="busy"):
                await seqsweep.z_set_velocity(2.0)
        finally:
            seqsweep._scan_task.cancel()
            seqsweep._scan_task = None

    _run(check)


def test_z_parks_at_the_park_position():
    async def check(seqsweep: SeqSweep):
        await seqsweep.z_move_abs(5000.0)
        await seqsweep._hal.z_stage.await_movement()
        await seqsweep.z_park()
        await seqsweep._hal.z_stage.await_movement()
        return await seqsweep._hal.z_stage.position_um.get()

    position = _run(check)
    assert position == pytest.approx(7000.0)  # the park position of the test rig
    assert position != pytest.approx(5000.0)


def test_z_cannot_be_parked_while_a_scan_or_shutdown_is_busy():
    async def check(seqsweep: SeqSweep):
        seqsweep._scan_task = asyncio.create_task(asyncio.sleep(5))  # a scan in progress
        try:
            with pytest.raises(RuntimeError, match="busy"):
                await seqsweep.z_park()
        finally:
            seqsweep._scan_task.cancel()
            seqsweep._scan_task = None

    _run(check)
