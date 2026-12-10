"""`vxl instrument` and `vxl check` without a person."""

import json
from pathlib import Path

from vxl.cli.instrument import Templates

from .support import vxl


def test_the_shipped_templates_are_named_by_package() -> None:
    shipped = Templates.shipped()

    assert "vxl_spim/z-step" in shipped
    assert Templates.describe("vxl_spim/z-step")


def test_an_added_instrument_is_listed_and_passes_the_check(tmp_path: Path) -> None:
    vxl(tmp_path, "setup", "--station", "--station-name", "rig-5", "--no-input")

    added = vxl(tmp_path, "instrument", "add", "bench", "--from", "vxl_spim/z-step", "--no-input")
    listed = vxl(tmp_path, "instrument", "--json")
    checked = vxl(tmp_path, "check", "--json")

    assert added.returncode == 0, added.stderr
    assert (tmp_path / "instruments" / "bench.voxel" / "rig.yaml").is_file()
    assert json.loads(listed.stdout) == [{"name": "bench", "problems": 0}]
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_a_name_in_use_is_refused(tmp_path: Path) -> None:
    vxl(tmp_path, "setup", "--station", "--station-name", "rig-5", "--no-input")
    vxl(tmp_path, "instrument", "add", "bench", "--from", "vxl_spim/z-step", "--no-input")

    again = vxl(tmp_path, "instrument", "add", "bench", "--from", "vxl_spim/z-step", "--no-input")

    assert again.returncode == 2
    assert "bench is in use already" in again.stderr


def test_check_shows_a_task_form_that_does_not_load_as_a_warning(tmp_path: Path) -> None:
    vxl(tmp_path, "setup", "--station", "--station-name", "rig-5", "--no-input")
    with (tmp_path / "voxel.yaml").open("a") as file:
        file.write("lab:\n  metadata:\n    Broken: no_such_module.Form\n")

    checked = vxl(tmp_path, "check", "--json")

    assert checked.returncode == 0, checked.stderr
    [warning] = json.loads(checked.stdout)["targets"][0]["violations"]
    assert warning["loc"] == ["lab", "metadata", "Broken"]
    assert warning["level"] == "warning"


def test_a_node_port_leaves_room_for_the_next_port(tmp_path: Path) -> None:
    (tmp_path / "voxel.yaml").write_text(
        "schema_version: 1\nid: 00000000-0000-0000-0000-000000000001\n"
        "nodes:\n  camera_2: {address: 'tcp://127.0.0.1:65535'}\n"
    )

    checked = vxl(tmp_path, "check", "--json")

    assert checked.returncode == 1
    [problem] = json.loads(checked.stdout)["targets"][0]["violations"]
    assert problem["loc"] == ["nodes", "camera_2", "address"]
    assert "Give a port from 1 to 65534: a node also uses the next port" in problem["msg"]
