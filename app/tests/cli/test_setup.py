"""`vxl setup` without a person: flags give the answers, and voxel.yaml's answers are the defaults of the next run."""

import secrets
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from vxl_app.cli import setup
from vxl_app.settings import (
    HubAddress,
    HubComputer,
    HubSettings,
    JoinResponse,
    NodesComputer,
    StationComputer,
    VoxelSettings,
    join_path,
)
from vxlib.domain.machine import MachineSettings
from vxlib.schema import new_id

from vxlib import cli

from .support import vxl


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    return tmp_path


TOKEN = secrets.token_hex(8)
"""The token that the hub of :func:`hub` gives every station that joins."""


@pytest.fixture
def hub() -> Iterator[tuple[str, list[str]]]:
    """A hub's server that answers every join with :data:`TOKEN`: a join code for it, and the paths it was joined
    at."""
    joins: list[str] = []

    class Join(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            joins.append(self.path)
            body = JoinResponse(hub_name="hub-1", token=TOKEN).model_dump_json().encode()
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


def test_a_station_joins_its_hub_after_the_review_and_keeps_its_token(home: Path, hub: tuple[str, list[str]]) -> None:
    code, joins = hub
    result = vxl(home, "setup", "--role", "station", "--station-name", "rig-7", "--join", code, "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert isinstance(settings, StationComputer)
    assert joins == [join_path(settings.id)]
    assert settings.id == settings.machine.id
    assert settings.hub == HubAddress(address=f"http://{code.rpartition('/')[0]}")
    assert f"VOXEL_STATION_TOKEN={TOKEN}" in (home / ".env").read_text()


def test_no_at_the_review_leaves_the_join_code_unused(
    home: Path, hub: tuple[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, joins = hub
    monkeypatch.setattr(cli, "confirm", lambda *_args, **_kwargs: False)  # the person answers No to Write?
    given = {
        "role": "station",
        "id": new_id(),
        "machine_store": str(home / "store"),
        "machine_scratch": str(home / "scratch"),
        "station_name": "rig-7",
        "hub_name": None,
        "network": False,
        "join": code,
        "node_address": None,
    }

    with cli.toolkit() as ui:
        setup.run(ui, True, given)

    assert joins == []
    assert not VoxelSettings.path().exists()


def test_a_station_gets_an_id_its_name_and_folders_in_the_voxel_home(home: Path) -> None:
    result = vxl(home, "setup", "--role", "station", "--station-name", "rig-5", "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert isinstance(settings, StationComputer)
    assert settings.station.name == "rig-5"
    assert MachineSettings.load().id == settings.machine.id
    assert settings.machine.store == home / "store"
    assert (home / "store").is_dir()
    assert "vxl instrument add" in result.stdout + result.stderr


def test_a_second_run_keeps_the_id_and_changes_only_what_a_flag_gives(home: Path) -> None:
    vxl(home, "setup", "--role", "station", "--station-name", "rig-5", "--no-input")
    first = VoxelSettings.load()

    result = vxl(home, "setup", "--station-name", "rig-6", "--no-input")

    assert result.returncode == 0, result.stderr
    second = VoxelSettings.load()
    assert second.machine.id == first.machine.id
    assert isinstance(second, StationComputer)
    assert second.station.name == "rig-6"
    assert second.machine == first.machine


def test_a_new_station_has_its_own_hub(home: Path) -> None:
    result = vxl(home, "setup", "--role", "station", "--station-name", "rig-5", "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert isinstance(settings, StationComputer)
    assert settings.hub == HubSettings(name="rig-5 lab")
    assert "vxl hub import FILE" in result.stdout + result.stderr


def test_a_second_run_keeps_the_comments_of_voxel_yaml(home: Path) -> None:
    vxl(home, "setup", "--role", "station", "--station-name", "rig-5", "--no-input")
    path = home / "voxel.yaml"
    path.write_text(path.read_text().replace("station:", "# the room with the big table\nstation:"))

    result = vxl(home, "setup", "--station-name", "rig-6", "--no-input")

    assert result.returncode == 0, result.stderr
    assert "# the room with the big table" in path.read_text()


def test_a_hub_writes_no_images_and_is_open_to_the_hub_network(home: Path) -> None:
    result = vxl(home, "setup", "--role", "hub", "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert isinstance(settings, HubComputer)
    assert settings.server.on_network
    assert "store:" not in (home / "voxel.yaml").read_text()
    assert settings.machine.id
    checked = vxl(home, "check")
    assert "A hub" in checked.stdout + checked.stderr


def test_a_station_can_switch_to_nodes(home: Path) -> None:
    vxl(home, "setup", "--role", "station", "--station-name", "rig-5", "--no-input")
    old_id = VoxelSettings.load().machine.id

    result = vxl(home, "setup", "--role", "nodes", "--node-address", "camera_2=tcp://127.0.0.1:5555", "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert isinstance(settings, NodesComputer)
    assert settings.machine.id == old_id
    assert "stops running its station" in result.stderr
    assert "stops running its hub" in result.stderr


def test_nodes_keep_their_full_addresses(home: Path) -> None:
    address = "camera_2=tcp://127.0.0.1:5555"

    result = vxl(home, "setup", "--role", "nodes", "--node-address", address, "--no-input")

    assert result.returncode == 0, result.stderr
    settings = VoxelSettings.load()
    assert isinstance(settings, NodesComputer)
    assert settings.nodes["camera_2"].address == "tcp://127.0.0.1:5555"


def test_a_flag_must_fit_the_role(home: Path) -> None:
    result = vxl(home, "setup", "--role", "nodes", "--station-name", "rig-5", "--no-input")

    assert result.returncode == 2
    assert "it needs --role station" in result.stderr
    assert not (home / "voxel.yaml").exists()


def test_a_configured_station_requires_a_machine_id(home: Path) -> None:
    (home / "voxel.yaml").write_text("machine: {}\nstation: {name: scope, hub: {name: Lab}}\n")
    checked = vxl(home, "check")
    assert checked.returncode == 1
    assert "machine.id" in checked.stderr


def test_a_hub_computer_needs_the_hub_network(home: Path) -> None:
    (home / "voxel.yaml").write_text(
        "schema_version: 1\nmachine:\n  id: a123456789abcdefghjkmnpqrs\nhub: {name: Lab}\n"
    )

    result = vxl(home, "check")

    assert result.returncode == 1
    assert "A hub computer needs server.host" in result.stderr


def test_a_node_computer_has_no_server(home: Path) -> None:
    nodes = "nodes: {camera_1: {address: 'tcp://127.0.0.1:5755'}}"
    (home / "voxel.yaml").write_text(
        f"schema_version: 1\nmachine:\n  id: a123456789abcdefghjkmnpqrs\n{nodes}\nserver: {{port: 8001}}\n"
    )

    result = vxl(home, "check")

    assert result.returncode == 1
    assert "nodes.server  Extra inputs are not permitted" in result.stderr  # the path starts with the role's tag
