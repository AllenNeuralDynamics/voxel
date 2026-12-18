import asyncio
import inspect
import threading
import time
from types import SimpleNamespace

import pytest
from seqsweep.devices.scan_controller.handle import ScanControllerHandle
from seqsweep.devices.scan_controller.simulated import SimulatedScanController
from seqsweep.devices.z_stage.handle import ZStageHandle
from seqsweep.devices.z_stage.simulated import SimulatedZStage
from seqsweep.hal import HAL
from seqsweep.rpc.seqsweep_rpc import SeqSweepRpc
from seqsweep.seqsweep import SeqSweep

from vxl.station.errors import StartupError

from .support import make_config, make_rig


def test_unknown_role_device_is_rejected_at_load():
    with pytest.raises(ValueError, match="Device 'missing' is not configured") as exc_info:
        make_rig(scan_controller="missing")
    (error,) = exc_info.value.errors()  # type: ignore[attr-defined]
    assert error["type"] == "rig.scan_controller.device_missing"
    assert error["loc"] == ("scan_controller",)


def test_hal_open_classifies_the_scan_controller():
    async def run() -> None:
        hal = HAL(make_rig())
        await hal.open()
        try:
            assert list(hal.scan_controllers) == ["acs"]
            assert isinstance(hal.scan_controller, ScanControllerHandle)
            assert hal.scan_controller is hal.scan_controllers["acs"]
            assert await hal.scan_controller.is_running.get() is False
            await hal.scan_controller.abort()
        finally:
            await hal.close()

    asyncio.run(run())


def test_hal_scan_controller_requires_open():
    with pytest.raises(RuntimeError, match="not open"):
        _ = HAL(make_rig()).scan_controller


def test_hal_open_fails_when_role_points_at_wrong_type(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedScanController, "_Device__kind", "camera")  # what the device says it is
    with pytest.raises(StartupError, match="is not a scan_controller device") as exc_info:
        asyncio.run(HAL(make_rig()).open())
    (problem,) = exc_info.value.problems
    assert problem.code == "hal.scan_controller.not_scan_controller"
    assert problem.loc == ("hal", "scan_controller")


def test_hal_open_skips_role_check_for_unavailable_device():
    hal = HAL(make_rig())
    assert hal._compatibility_problems({"acs", "z"}) == []


def test_seqsweep_open_succeeds_with_simulated_scan_controller():
    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig()))
        await seqsweep.open()
        try:
            assert await seqsweep.check_job_status() == {"status": "idle", "error": None}
        finally:
            await seqsweep.close()

    asyncio.run(run())


def test_seqsweep_open_fails_when_role_points_at_wrong_type(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedScanController, "_Device__kind", "camera")  # what the device says it is
    with pytest.raises(StartupError, match="is not a scan_controller device"):
        asyncio.run(SeqSweep(make_config(make_rig())).open())


def test_rpc_serves_sync_methods_with_the_core_signature():
    seqsweep = SeqSweep(make_config(make_rig()))
    rpc = SeqSweepRpc(seqsweep)
    rpc.open()
    try:
        assert rpc.check_job_status() == {"status": "idle", "error": None}  # type: ignore[attr-defined]
        assert not inspect.iscoroutinefunction(rpc.start_acquisition)  # type: ignore[attr-defined]
        assert inspect.signature(rpc.start_acquisition) == inspect.signature(seqsweep.start_acquisition)  # type: ignore[attr-defined]
        assert rpc.start_acquisition.__doc__ == seqsweep.start_acquisition.__doc__  # type: ignore[attr-defined]
    finally:
        rpc.close()
    rpc.close()  # safe to call twice


def test_rpc_open_failure_stops_the_loop_thread(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedScanController, "_Device__kind", "camera")  # what the device says it is
    rpc = SeqSweepRpc(SeqSweep(make_config(make_rig())))
    with pytest.raises(StartupError, match="is not a scan_controller device"):
        rpc.open()
    assert not rpc._loop.running


def test_hal_open_classifies_the_z_stage():
    async def run() -> None:
        hal = HAL(make_rig())
        await hal.open()
        try:
            assert list(hal.z_stages) == ["z"]
            assert isinstance(hal.z_stage, ZStageHandle)
            assert hal.z_stage is hal.z_stages["z"]
        finally:
            await hal.close()

    asyncio.run(run())


def test_hal_z_stage_requires_open():
    with pytest.raises(RuntimeError, match="not open"):
        _ = HAL(make_rig()).z_stage


def test_hal_open_fails_when_z_role_points_at_wrong_type(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedZStage, "_Device__kind", "camera")  # what the device says it is
    with pytest.raises(StartupError, match="is not a z_stage device") as exc_info:
        asyncio.run(HAL(make_rig()).open())
    (problem,) = exc_info.value.problems
    assert problem.code == "hal.z_stage.not_z_stage"
    assert problem.loc == ("hal", "z_stage")


def test_z_stage_handle_moves_waits_and_parks():
    async def run() -> None:
        hal = HAL(make_rig())
        await hal.open()
        try:
            z = hal.z_stage
            assert await z.position_um.get() == 7000  # starts parked
            await z.move_abs(5000, velocity_mm_s=1.0)
            await z.await_movement()
            assert await z.position_um.get() == 5000
            assert not await z.read_is_moving()
            with pytest.raises(Exception, match="outside the limits"):  # a move outside limits_um is refused
                await z.move_abs(1000)
            assert await z.position_um.get() == 5000
            await z.park()
            await z.await_movement()
            assert await z.position_um.get() == 7000
            await z.abort()  # safe when idle
        finally:
            await hal.close()

    asyncio.run(run())


def test_z_stage_handle_reads_the_settings():
    async def run() -> None:
        hal = HAL(make_rig(z_init={"settle_s": 0.1, "motion_timeout_s": 30}))
        await hal.open()
        try:
            z = hal.z_stage
            assert (await z.limits_um.get()).model_dump() == {"min_um": 3000.0, "max_um": 7000.0}
            assert await z.settle_s.get() == 0.1
            assert await z.motion_timeout_s.get() == 30
        finally:
            await hal.close()

    asyncio.run(run())


def test_z_stage_await_movement_waits_for_the_settle_time():
    async def run() -> float:
        hal = HAL(make_rig(z_init={"settle_s": 0.3}))
        await hal.open()
        try:
            started = time.monotonic()
            await hal.z_stage.await_movement()
            return time.monotonic() - started
        finally:
            await hal.close()

    assert asyncio.run(run()) >= 0.3


def test_await_referenced_asks_twice_a_second_not_twenty_times(monkeypatch: pytest.MonkeyPatch):
    answers = iter([False, False, True])  # the reference move ends at the third read
    monkeypatch.setattr(SimulatedZStage, "read_is_referenced", lambda _self: next(answers))
    pauses: list[float] = []

    async def record(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(
        "seqsweep.devices.z_stage.handle.asyncio", SimpleNamespace(sleep=record, timeout=asyncio.timeout)
    )

    async def run() -> None:
        hal = HAL(make_rig())
        await hal.open()
        try:
            await hal.z_stage.await_referenced(timeout_s=5)
        finally:
            await hal.close()

    asyncio.run(run())
    assert pauses == [0.5, 0.5]  # a reference move takes seconds: no need to ask every 50 ms


def test_z_stage_await_movement_times_out_when_the_move_does_not_end(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedZStage, "read_is_moving", lambda _self: True)

    async def run() -> None:
        hal = HAL(make_rig())
        await hal.open()
        try:
            await hal.z_stage.await_movement(timeout_s=0.2)
        finally:
            await hal.close()

    with pytest.raises(TimeoutError, match="did not end"):
        asyncio.run(run())


def test_z_stage_await_movement_times_out_even_when_the_status_read_hangs(monkeypatch: pytest.MonkeyPatch):
    release = threading.Event()

    def hanging_is_moving(_self) -> bool:
        release.wait(5)  # a stage that does not answer
        return True

    monkeypatch.setattr(SimulatedZStage, "read_is_moving", hanging_is_moving)

    async def run() -> float:
        hal = HAL(make_rig())
        await hal.open()
        start = time.monotonic()
        try:
            with pytest.raises(TimeoutError, match="did not end"):
                await hal.z_stage.await_movement(timeout_s=0.2)
            return time.monotonic() - start
        finally:
            release.set()
            await hal.close()

    assert asyncio.run(run()) < 2  # the deadline held, instead of waiting for the read
