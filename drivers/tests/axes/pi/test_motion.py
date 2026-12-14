import asyncio
from collections.abc import AsyncGenerator
from time import monotonic
from unittest.mock import Mock

import pytest
from rigup.node import LocalAdapter
from vxl_core.devices.axes.continuous.linear import LinearAxisHandle
from vxl_drivers.axes.pi import PIE665Axis, e665
from vxlib.issues import RemoteError


@pytest.fixture
async def handle(gcs: Mock) -> AsyncGenerator[LinearAxisHandle]:
    gcs.qSVO.return_value = {"A": True}
    gcs.qOVF.return_value = {"A": False}
    gcs.qONT.return_value = {"A": True}
    gcs.qPOS.return_value = {"A": 12.5}
    gcs.qMOV.return_value = {"A": 12.5}
    gcs.MOV.side_effect = lambda axis, target: gcs.qMOV.return_value.update({axis: target})

    axis = PIE665Axis("z", travel_um=100, com_port=3, lower_limit=10, upper_limit=90, enable_servo=False)
    handle = LinearAxisHandle(LocalAdapter(axis.make_controller()))
    try:
        yield handle
    finally:
        await handle.close()


async def test_small_step_waits_for_the_sensor_even_with_on_target_asserted(
    handle: LinearAxisHandle, gcs: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Mock(return_value=1.0)
    monkeypatch.setattr(e665, "monotonic", clock)
    await handle.move_to(12.6)
    assert await handle.is_moving.get()

    # 0.1 µm is inside the 0.25 µm tolerance even at the old position.
    for elapsed in (2.0, 2.01, 2.02, 2.03):
        clock.return_value = elapsed
        assert await handle.is_moving.get()
    gcs.qPOS.return_value = {"A": 12.6}
    clock.side_effect = monotonic
    await handle.wait_until_still(timeout_s=1.0)


async def test_settling_needs_consecutive_spaced_samples_after_the_minimum_time(
    handle: LinearAxisHandle, gcs: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Mock(return_value=1.0)
    monkeypatch.setattr(e665, "monotonic", clock)
    assert await handle.step_time(0.1) == pytest.approx(0.040)
    await handle.move_to(40)
    gcs.qPOS.return_value = {"A": 40.0}

    # Three good reads before 30 ms cannot finish this move.
    for instant in (1.005, 1.012, 1.020):
        clock.return_value = instant
        assert await handle.is_moving.get()

    # Two polls of the same sample and another spaced sample count as two.
    for instant in (1.031, 1.031, 1.039):
        clock.return_value = instant
        assert await handle.is_moving.get()

    gcs.qONT.return_value = {"A": False}
    assert await handle.is_moving.get()
    gcs.qONT.return_value = {"A": True}
    for instant in (1.05, 1.06):
        clock.return_value = instant
        assert await handle.is_moving.get()
    clock.return_value = 1.07
    assert not await handle.is_moving.get()


async def test_halt_can_retarget_to_the_sensor_during_a_wait(handle: LinearAxisHandle, gcs: Mock) -> None:
    loop = asyncio.get_running_loop()
    polled = asyncio.Event()

    def on_target(axis: str) -> dict[str, bool]:
        loop.call_soon_threadsafe(polled.set)
        return {axis: True}

    gcs.qONT.side_effect = on_target
    async with asyncio.timeout(2), asyncio.TaskGroup() as group:
        wait = group.create_task(handle.move_to(80, wait=True))
        await polled.wait()
        assert not wait.done()
        await handle.halt()
        gcs.MOV.assert_called_with("A", 12.5)


async def test_home_respects_the_same_overflow_fault_as_move(handle: LinearAxisHandle, gcs: Mock) -> None:
    gcs.qOVF.return_value = {"A": True}
    with pytest.raises(RemoteError, match="overflow"):
        await handle.call("go_home")
    gcs.MOV.assert_not_called()

    gcs.qOVF.return_value = {"A": False}
    await handle.call("go_home")
    gcs.MOV.assert_called_once_with("A", 50.0)


async def test_reported_limits_match_reachable_positions_for_the_session(handle: LinearAxisHandle, gcs: Mock) -> None:
    limits = await handle.get_limits()
    assert limits == (10, 90)
    assert await handle.position.get() == 12.5
    for action, args in (("set_limits", (0, 100)), ("set_zero_here", ()), ("set_logical_position", (0,))):
        with pytest.raises(RemoteError, match="Unknown operation"):
            await handle.call(action, *args)
    with pytest.raises(RemoteError, match="cannot reach"):
        await handle.move_to(95)
    gcs.MOV.assert_not_called()
    await handle.move_to(limits.high)
    gcs.MOV.assert_called_once_with("A", 90)
    assert await handle.get_limits() == limits


async def test_servo_off_refuses_moves_and_leaves_the_target_alone_on_halt(handle: LinearAxisHandle, gcs: Mock) -> None:
    gcs.qSVO.return_value = {"A": False}
    with pytest.raises(RemoteError, match=r"(?i)servo.*off"):
        await handle.move_to(60.0)
    await handle.halt()
    gcs.MOV.assert_not_called()
