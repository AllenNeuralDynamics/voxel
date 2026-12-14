import sys
import threading
from pathlib import Path

import pytest
from rigup.device import Device

from vxl.cli.console import Session, load_configs

from .support import vxl


class _Hub(Device, kind="generic"):
    """A controller box that hands out its slots, like an Oxxius combiner or an ASI Tiger."""

    def __init__(self, device_id: str) -> None:
        super().__init__(device_id=device_id)
        self._reserved: list[tuple[str, str]] = []

    def reserve(self, owner: str) -> None:
        self._reserved.append((owner, threading.current_thread().name))


class _Slot(Device, kind="generic"):
    """A device that claims its slot on the hub while it is built, as the Oxxius lasers and Tiger axes do."""

    def __init__(self, device_id: str, *, hub: _Hub) -> None:
        super().__init__(device_id=device_id)
        hub.reserve(device_id)


def test_load_configs_reads_the_devices_of_the_rig_and_its_nodes(tmp_path: Path) -> None:
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        "target: vxl_spim.Microscope\n"
        "devices:\n  laser: {target: vxl_core.devices.light.simulated.SimulatedLaser}\n"
        "nodes:\n  cams:\n    devices:\n      camera: {target: vxl_core.devices.camera.simulated.SimulatedCamera}\n"
    )

    assert sorted(load_configs(rig)) == ["camera", "laser"]


def test_load_configs_refuses_a_file_without_devices(tmp_path: Path) -> None:
    rig = tmp_path / "rig.yaml"
    rig.write_text("name: empty\n")

    with pytest.raises(ValueError, match="No devices"):
        load_configs(rig)


def test_session_opens_devices_that_share_an_open_wiring_one_after_another(tmp_path: Path) -> None:
    """The shell opens 1 device at a time. The 2nd laser joins the wiring after the wiring has its own thread."""
    laser = (
        "{target: vxl_core.devices.light.simulated.SimulatedLaser,"
        " init: {wavelength: 488, low: 0, high: 10, pins: [ttl_in], wiring: wires}}"
    )
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        "devices:\n"
        "  wires: {target: vxl_core.devices.simulated.SimulatedWiring, init: {wiring: {}}}\n"
        f"  laser_488: {laser}\n"
        f"  laser_561: {laser}\n"
    )
    session = Session(load_configs(rig))
    try:
        assert session.open("laser_488") == (["wires", "laser_488"], {})
        assert session.open("laser_561") == (["laser_561"], {})
    finally:
        assert session.close() == {}


def test_session_opens_a_device_that_calls_its_open_hub_while_it_is_built(tmp_path: Path) -> None:
    """The hub is open, so its controller's thread owns it: the 2nd slot's call to it goes to that thread."""
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        "devices:\n"
        f"  hub: {{target: {__name__}._Hub}}\n"
        f"  slot_1: {{target: {__name__}._Slot, init: {{hub: hub}}}}\n"
        f"  slot_2: {{target: {__name__}._Slot, init: {{hub: hub}}}}\n"
    )
    session = Session(load_configs(rig))
    try:
        assert session.open("hub") == (["hub"], {})
        assert session.open("slot_1") == (["slot_1"], {})
        assert session.open("slot_2") == (["slot_2"], {})
        hub = session.devices["hub"]
        assert isinstance(hub, _Hub)
        assert hub._reserved == [("slot_1", "device-hub"), ("slot_2", "device-hub")]
    finally:
        assert session.close() == {}


@pytest.mark.skipif(sys.platform == "win32", reason="No readline on Windows, so no devices-history")
def test_the_devices_shell_reads_sets_and_refuses_values(tmp_path: Path) -> None:
    vxl(tmp_path, "setup", "--station", "--station-name", "rig-5", "--no-input")
    vxl(tmp_path, "instrument", "add", "bench", "--from", "vxl_spim/z-step", "--no-input")
    typed = "x_axis.acceleration = 5\nx_axis.acceleration\nx_axis.acceleration = 1e9\nexit()\n"

    shell = vxl(tmp_path, "devices", "bench", typed=typed)

    assert shell.returncode == 0, shell.stderr
    assert "bench> 5.0" in shell.stdout
    assert "ValueError: 1000000000.0 is above the limit" in shell.stderr
    assert (tmp_path / "cache" / "devices-history").is_file()
