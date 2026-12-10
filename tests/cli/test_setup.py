"""`vxl setup` without a person: flags give the answers, and voxel.yaml's answers are the defaults of the next run."""

from pathlib import Path

import pytest

from vxl.settings import VoxelSettings

from .support import vxl


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    return tmp_path


def test_a_station_gets_an_id_its_name_and_folders_in_the_voxel_home(home: Path) -> None:
    result = vxl(home, "setup", "--station", "--station-name", "rig-5", "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert settings.station is not None
    assert settings.station.name == "rig-5"
    assert settings.machine.store == home / "store"
    assert (home / "store").is_dir()
    assert "vxl instrument add" in result.stdout + result.stderr


def test_a_second_run_keeps_the_id_and_changes_only_what_a_flag_gives(home: Path) -> None:
    vxl(home, "setup", "--station", "--station-name", "rig-5", "--no-input")
    first = VoxelSettings.load()

    result = vxl(home, "setup", "--station-name", "rig-6", "--no-input")

    assert result.returncode == 0, result.stderr
    second = VoxelSettings.load()
    assert second.id == first.id
    assert second.station is not None
    assert second.station.name == "rig-6"
    assert second.machine == first.machine


def test_a_lab_next_to_the_station_is_a_lab_block(home: Path) -> None:
    result = vxl(home, "setup", "--station", "--station-name", "rig-5", "--lab", "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert settings.lab is not None
    assert settings.lab.name == "rig-5 lab"
    assert "vxl setup edit" in result.stdout + result.stderr


def test_nodes_keep_their_full_addresses(home: Path) -> None:
    address = "camera_2=tcp://127.0.0.1:5555"

    result = vxl(home, "setup", "--nodes", "--node-address", address, "--no-input")

    assert result.returncode == 0, result.stderr
    nodes = VoxelSettings.load().nodes
    assert nodes is not None
    assert nodes["camera_2"].address == "tcp://127.0.0.1:5555"


def test_nodes_cannot_share_a_computer_with_a_station(home: Path) -> None:
    result = vxl(home, "setup", "--nodes", "--station", "--no-input")

    assert result.returncode == 2
    assert "stand alone" in result.stderr
    assert not (home / "voxel.yaml").exists()


def test_the_labs_settings_need_a_station(home: Path) -> None:
    (home / "voxel.yaml").write_text("schema_version: 1\nid: 1b2c3d4e-5f60-4718-9a2b-3c4d5e6f7a8b\nlab: {name: Lab}\n")

    result = vxl(home, "check")

    assert result.returncode == 1
    assert "The lab's settings need a station next to them" in result.stderr
