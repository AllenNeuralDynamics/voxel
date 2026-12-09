from pathlib import Path

import pytest

from vxl.cli.devices.session import Session, load_configs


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
