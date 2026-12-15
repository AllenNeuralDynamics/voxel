"""`vxl setup` without a person: flags give the answers, and voxel.yaml's answers are the defaults of the next run."""

import secrets
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from vxlib.schema import new_id

from vxl.cli import setup
from vxl.settings import ComputerRole, LabSettings, VoxelSettings
from vxl.web.uplink import JoinResponse
from vxlib import cli

from .support import vxl


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    return tmp_path


TOKEN = secrets.token_hex(8)
"""The token that the lab of :func:`lab` gives every station that joins."""


@pytest.fixture
def lab() -> Iterator[tuple[str, list[str]]]:
    """A lab's server that answers every join with :data:`TOKEN`: a join code for it, and the paths it was joined
    at."""
    joins: list[str] = []

    class Join(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            joins.append(self.path)
            body = JoinResponse(lab_name="lab-1", token=TOKEN).model_dump_json().encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Join)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"127.0.0.1:{server.server_port}/K7QF-2M9X", joins
    finally:
        server.shutdown()
        server.server_close()


def test_a_station_joins_its_lab_after_the_review_and_keeps_its_token(home: Path, lab: tuple[str, list[str]]) -> None:
    code, joins = lab
    result = vxl(home, "setup", "--station", "--no-lab", "--station-name", "rig-7", "--join", code, "--no-input")

    assert result.returncode == 0, result.stderr
    assert len(joins) == 1
    assert VoxelSettings.load().lab == f"http://{code.rpartition('/')[0]}"
    assert f"VOXEL_STATION_TOKEN={TOKEN}" in (home / ".env").read_text()


def test_no_at_the_review_leaves_the_join_code_unused(
    home: Path, lab: tuple[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, joins = lab
    monkeypatch.setattr(cli, "confirm", lambda *_args, **_kwargs: False)  # the person answers No to Write?
    given = {
        "station": True,
        "lab": False,
        "nodes": False,
        "id": new_id(),
        "machine_store": str(home / "store"),
        "machine_scratch": str(home / "scratch"),
        "station_name": "rig-7",
        "lab_name": None,
        "network": False,
        "join": code,
        "node_address": None,
    }

    with cli.toolkit() as ui:
        setup.run(ui, True, given)

    assert joins == []
    assert not VoxelSettings.path().exists()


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
    assert isinstance(settings.lab, LabSettings)
    assert settings.lab.name == "rig-5 lab"
    assert "vxl lab import FILE" in result.stdout + result.stderr


def test_a_second_run_keeps_the_comments_of_voxel_yaml(home: Path) -> None:
    vxl(home, "setup", "--station", "--station-name", "rig-5", "--no-input")
    path = home / "voxel.yaml"
    path.write_text(path.read_text().replace("station:", "# the room with the big table\nstation:"))

    result = vxl(home, "setup", "--station-name", "rig-6", "--no-input")

    assert result.returncode == 0, result.stderr
    assert "# the room with the big table" in path.read_text()


def test_a_lab_alone_writes_no_images_and_is_open_to_the_lab_network(home: Path) -> None:
    result = vxl(home, "setup", "--lab", "--no-station", "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert settings.roles == {ComputerRole.LAB}
    assert settings.server.on_network
    assert "machine" not in (home / "voxel.yaml").read_text()
    checked = vxl(home, "check")
    assert "A lab" in checked.stdout + checked.stderr


def test_a_station_can_switch_to_nodes(home: Path) -> None:
    vxl(home, "setup", "--station", "--station-name", "rig-5", "--no-input")

    result = vxl(home, "setup", "--nodes", "--node-address", "camera_2=tcp://127.0.0.1:5555", "--no-input")

    assert result.returncode == 0, result.stderr
    assert VoxelSettings.load().roles == {ComputerRole.NODES}
    assert "stops running its station" in result.stderr
    assert "stops running its lab" in result.stderr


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


def test_a_lab_without_a_station_needs_the_lab_network(home: Path) -> None:
    (home / "voxel.yaml").write_text("schema_version: 1\nid: a123456789abcdefghjkmnpqrs\nlab: {name: Lab}\n")

    result = vxl(home, "check")

    assert result.returncode == 1
    assert "A lab without a station needs server.host" in result.stderr


def test_a_node_computer_has_no_server(home: Path) -> None:
    nodes = "nodes: {camera_1: {address: 'tcp://127.0.0.1:5755'}}"
    (home / "voxel.yaml").write_text(
        f"schema_version: 1\nid: a123456789abcdefghjkmnpqrs\n{nodes}\nserver: {{port: 8001}}\n"
    )

    result = vxl(home, "check")

    assert result.returncode == 1
    assert "A file with nodes has no server" in result.stderr
