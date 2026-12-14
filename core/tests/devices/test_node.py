"""The node monitor reports the process of its node and the machine it runs on."""

from collections.abc import AsyncIterator

import pytest
from rigup.config import RigConfig
from rigup.rig import Rig
from vxl_core.devices.node import NodeMonitorHandle
from vxl_core.machine import Machine

_MONITOR = {"target": "vxl_core.devices.node.NodeMonitor"}
_CAMERA = {"target": "vxl_core.devices.camera.simulated.SimulatedCamera"}


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    """A rig with a monitor in this process, and a monitor and a camera on a node of its own."""
    config = RigConfig.model_validate(
        {
            "devices": {"monitor": _MONITOR},
            "nodes": {"cam_node": {"devices": {"cam_monitor": _MONITOR, "camera": _CAMERA}}},
        }
    )
    rig = Rig(config, name="test")
    await rig.open()
    yield rig
    await rig.close()


@pytest.mark.slow
async def test_each_monitor_reports_its_own_process_and_the_shared_machine(rig: Rig) -> None:
    assert rig.build_errors == {}
    here, there = (NodeMonitorHandle.wrap(rig.devices[dev_id]) for dev_id in ("monitor", "cam_monitor"))

    assert (await here.interface()).kind == "node_monitor"
    assert (await here.interface()).operations == {}
    assert here.pid.value != there.pid.value
    assert here.hostname.value == there.hostname.value == Machine.hostname()
    assert here.cpu_count.value == there.cpu_count.value


@pytest.mark.slow
async def test_a_monitor_lists_the_processes_of_its_machine_and_their_claims(rig: Rig) -> None:
    monitor = NodeMonitorHandle.wrap(rig.devices["monitor"])

    listed = {entry.name: entry.claims for entry in await monitor.processes.get()}

    assert listed == {"monitor": {}, "cam_monitor": {"ram": {"camera": 1.0}}}
