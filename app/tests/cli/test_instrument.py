"""`vxl instrument` and `vxl check` without a person."""

import json
from pathlib import Path

from vxl_app.cli.instrument import Templates

from .support import vxl


def test_the_shipped_templates_are_named_by_package() -> None:
    shipped = Templates.shipped()

    assert "vxl_spim/z-step" in shipped
    assert Templates.describe("vxl_spim/z-step")


def test_an_added_instrument_is_listed_and_passes_the_check(tmp_path: Path) -> None:
    vxl(tmp_path, "setup", "--role", "station", "--station-name", "rig-5", "--no-input")

    added = vxl(tmp_path, "instrument", "add", "bench", "--from", "vxl_spim/z-step", "--no-input")
    listed = vxl(tmp_path, "instrument", "--json")
    checked = vxl(tmp_path, "check", "--json")

    assert added.returncode == 0, added.stderr
    assert (tmp_path / "instruments" / "bench.voxel" / "rig.yaml").is_file()
    assert json.loads(listed.stdout) == [{"name": "bench", "problems": 0}]
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_a_name_in_use_is_refused(tmp_path: Path) -> None:
    vxl(tmp_path, "setup", "--role", "station", "--station-name", "rig-5", "--no-input")
    vxl(tmp_path, "instrument", "add", "bench", "--from", "vxl_spim/z-step", "--no-input")

    again = vxl(tmp_path, "instrument", "add", "bench", "--from", "vxl_spim/z-step", "--no-input")

    assert again.returncode == 2
    assert "bench is in use already" in again.stderr


def test_a_node_port_leaves_room_for_the_next_port(tmp_path: Path) -> None:
    (tmp_path / "voxel.yaml").write_text(
        "schema_version: 1\nmachine:\n  id: a000000000000000000000000a\nnodes:\n  camera_2: {address: 'tcp://127.0.0.1:65535'}\n"
    )

    checked = vxl(tmp_path, "check", "--json")

    assert checked.returncode == 1
    [problem] = json.loads(checked.stdout)["targets"][0]["violations"]
    assert problem["loc"] == ["nodes", "nodes", "camera_2", "address"]  # the path starts with the role's tag
    assert "Give a port from 1 to 65534: a node also uses the next port" in problem["msg"]
