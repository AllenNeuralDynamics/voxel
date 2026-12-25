"""`vxl start`: it checks every part before it starts any, gives each child its command, and stops each child."""

import asyncio
import signal
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from vxl_app.cli.start import ChildProcess, Start
from vxl_app.hub.db import HUB_RECORDS_SCHEMA
from vxl_app.settings import NodesComputer, NodeSettings
from vxlib.cli import toolkit
from vxlib.domain.machine import MachineSettings

from .support import vxl

ID = "a000000000000000000000000a"


def test_a_node_whose_host_is_not_here_stops_every_part(tmp_path: Path) -> None:
    (tmp_path / "voxel.yaml").write_text(
        f"schema_version: 1\nmachine:\n  id: {ID}\nnodes:\n"
        "  camera_2: {address: 'tcp://10.255.255.1:5755'}\n"
        "  camera_3: {address: 'tcp://127.0.0.1:5757'}\n"
    )

    result = vxl(tmp_path, "start")

    assert result.returncode == 2
    assert "camera_2 cannot start: 10.255.255.1 is not an address of this computer now." in result.stderr
    assert "Node camera_3" not in result.stderr


def test_a_file_without_a_role_starts_nothing(tmp_path: Path) -> None:
    (tmp_path / "voxel.yaml").write_text(f"schema_version: 1\nmachine:\n  id: {ID}\n")

    result = vxl(tmp_path, "start")

    assert result.returncode == 1
    assert "Give 1 section of station, hub and nodes" in result.stderr


def test_incompatible_databases_stop_startup_before_any_part_runs(tmp_path: Path) -> None:
    (tmp_path / "voxel.yaml").write_text(f"machine:\n  id: {ID}\nstation: {{name: scope, hub: {{name: Lab}}}}\n")
    station = tmp_path / "stations" / ID / "records.sqlite3"
    hub = tmp_path / "hub" / "records.sqlite3"
    for path, version in ((station, HUB_RECORDS_SCHEMA.version), (hub, HUB_RECORDS_SCHEMA.version + 1)):
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute(f"PRAGMA application_id = {HUB_RECORDS_SCHEMA.application_id}")
            db.execute(f"PRAGMA user_version = {version}")
    before = [path.read_bytes() for path in (station, hub)]

    result = vxl(tmp_path, "start")

    assert result.returncode == 2
    assert "Incompatible database format" in result.stderr
    output = "".join(result.stderr.split())
    assert str(station.relative_to(tmp_path)) in output
    assert str(hub.relative_to(tmp_path)) in output
    assert result.stderr.count("VOXEL_HOME") == 1
    assert "Traceback" not in result.stderr
    assert [path.read_bytes() for path in (station, hub)] == before
    assert not (station.parent / "hub-outbox.sqlite3").exists()


def test_a_node_runs_as_a_child_of_vxl_start_at_its_address() -> None:
    node = NodeSettings(address="tcp://127.0.0.1:5755")
    settings = NodesComputer(machine=MachineSettings(id=ID), nodes={"camera_2": node})

    command = list(Start(toolkit(), settings, debug=True)._node("camera_2", node)._command)

    assert command[1:] == ["-m", "vxl.devices.node", "camera_2", "tcp://127.0.0.1:5755", "1"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows terminate() kills at once: no SIGTERM to ignore")
def test_a_child_that_does_not_stop_is_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ChildProcess, "STOP_WAIT_S", 0.2)
    stubborn = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(60)"
    child = ChildProcess(toolkit(), "A stubborn child", [])

    async def stop() -> int | None:
        process = await asyncio.create_subprocess_exec(sys.executable, "-c", stubborn, stdout=asyncio.subprocess.PIPE)
        assert process.stdout is not None
        await process.stdout.readline()  # it ignores SIGTERM now
        await child._stop(process)
        return process.returncode

    assert asyncio.run(stop()) == -signal.SIGKILL
