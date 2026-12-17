import asyncio
import inspect

import pytest
from seqsweep.config import SeqSweepConfig
from seqsweep.devices.scan_controller.handle import ScanControllerHandle
from seqsweep.devices.scan_controller.simulated import SimulatedScanController
from seqsweep.hal import HAL
from seqsweep.rpc.seqsweep_rpc import SeqSweepRpc
from seqsweep.seqsweep import SeqSweep
from seqsweep.seqsweep_config_model import OpticsConfig, SeqSweepInstrumentConfig, SeqSweepInstrumentDefaults

from vxl.station.errors import StartupError

ACS_TARGET = "seqsweep.devices.scan_controller.simulated.SimulatedScanController"
ACS_INIT = {"move_velocity_mm_s": 50, "motion_timeout_s": 60}
DEFAULTS = SeqSweepInstrumentDefaults(
    scan_axis="x",
    optics=OpticsConfig(tdi_pixel_um=5.0, magnification=20.0, tdi_image_width_px=4352),
    chamber_edge_margin_mm=10,
    scan_safe_range_mm=(125.0, 178.75),
    max_line_rate_hz=470000,
    chambers_step_mm={1: 200.25, 2: 155.0, 3: 109.75},
)


def _rig(scan_controller: str = "acs") -> SeqSweepConfig:
    return SeqSweepConfig(
        devices={"acs": {"target": ACS_TARGET, "init": ACS_INIT}},
        scan_controller=scan_controller,
    )


def _config(rig: SeqSweepConfig) -> SeqSweepInstrumentConfig:
    return SeqSweepInstrumentConfig(rig=rig, default=DEFAULTS)


def test_unknown_role_device_is_rejected_at_load():
    with pytest.raises(ValueError, match="Device 'missing' is not configured") as exc_info:
        _rig(scan_controller="missing")
    (error,) = exc_info.value.errors()  # type: ignore[attr-defined]
    assert error["type"] == "rig.scan_controller.device_missing"
    assert error["loc"] == ("scan_controller",)


def test_hal_open_classifies_the_scan_controller():
    async def run() -> None:
        hal = HAL(_rig())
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
        _ = HAL(_rig()).scan_controller


def test_hal_open_fails_when_role_points_at_wrong_type(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedScanController, "_Device__kind", "camera")  # what the device says it is
    with pytest.raises(StartupError, match="is not a scan_controller device") as exc_info:
        asyncio.run(HAL(_rig()).open())
    (problem,) = exc_info.value.problems
    assert problem.code == "hal.scan_controller.not_scan_controller"
    assert problem.loc == ("hal", "scan_controller")


def test_hal_open_skips_role_check_for_unavailable_device():
    hal = HAL(_rig())
    assert hal._compatibility_problems({"acs"}) == []


def test_seqsweep_open_succeeds_with_simulated_scan_controller():
    async def run() -> None:
        seqsweep = SeqSweep(_config(_rig()))
        await seqsweep.open()
        try:
            assert await seqsweep.check_job_status() == {"status": "idle", "error": None}
        finally:
            await seqsweep.close()

    asyncio.run(run())


def test_seqsweep_open_fails_when_role_points_at_wrong_type(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(SimulatedScanController, "_Device__kind", "camera")  # what the device says it is
    with pytest.raises(StartupError, match="is not a scan_controller device"):
        asyncio.run(SeqSweep(_config(_rig())).open())


def test_rpc_serves_sync_methods_with_the_core_signature():
    seqsweep = SeqSweep(_config(_rig()))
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
    rpc = SeqSweepRpc(SeqSweep(_config(_rig())))
    with pytest.raises(StartupError, match="is not a scan_controller device"):
        rpc.open()
    assert not rpc._loop.running
