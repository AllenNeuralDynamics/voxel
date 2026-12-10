import sys
from pathlib import Path

import pytest

from vxl.cli.session import Session, load_configs

from .support import vxl


def test_load_configs_reads_the_devices_of_the_rig_and_its_nodes(tmp_path: Path) -> None:
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        "target: vxl_spim.Microscope\n"
        "devices:\n  laser: {target: vxl.devices.light.simulated.SimulatedLaser}\n"
        "nodes:\n  cams:\n    devices:\n      camera: {target: vxl.devices.camera.simulated.SimulatedCamera}\n"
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
        "{target: vxl.devices.light.simulated.SimulatedLaser,"
        " init: {wavelength: 488, low: 0, high: 10, pins: [ttl_in], wiring: wires}}"
    )
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        "devices:\n"
        "  wires: {target: vxl.devices.simulated.SimulatedWiring, init: {wiring: {}}}\n"
        f"  laser_488: {laser}\n"
        f"  laser_561: {laser}\n"
    )
    session = Session(load_configs(rig))
    try:
        assert session.open("laser_488") == (["wires", "laser_488"], {})
        assert session.open("laser_561") == (["laser_561"], {})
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
    assert (tmp_path / "devices-history").is_file()
