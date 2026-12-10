"""`vxl start`: it checks every part before it starts any, gives each child its command, and stops each child."""

import asyncio
import signal
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest

import vxl.web.station.service as service_module
from vxl.cli.kit.style import toolkit
from vxl.cli.start import ChildProcess, Start
from vxl.settings import NodeSettings, ServerSettings, StationSettings, VoxelSettings

from .support import vxl

ID = UUID(int=1)


def test_a_node_whose_host_is_not_here_stops_every_part(tmp_path: Path) -> None:
    (tmp_path / "voxel.yaml").write_text(
        f"schema_version: 1\nid: {ID}\nnodes:\n"
        "  camera_2: {address: 'tcp://10.255.255.1:5755'}\n"
        "  camera_3: {address: 'tcp://127.0.0.1:5757'}\n"
    )

    result = vxl(tmp_path, "start")

    assert result.returncode == 2
    assert "camera_2 cannot start: 10.255.255.1 is not an address of this computer now." in result.stderr
    assert "Node camera_3" not in result.stderr


def test_a_station_without_the_web_extra_cannot_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "vxl.web.station.service")
    monkeypatch.setitem(sys.modules, "fastapi", None)  # import fastapi now fails as if it were not installed
    settings = VoxelSettings(id=ID, station=StationSettings(name="scope"))

    [(text, hint)] = Start.problems(settings)

    assert "fastapi is missing" in text
    assert hint is not None
    assert "vxl[web]" in hint


def test_a_server_command_that_is_not_a_program_stops_every_part() -> None:
    server = ServerSettings(command="no-such-vxl-server", port=58123)
    settings = VoxelSettings(id=ID, station=StationSettings(name="scope", server=server))

    problems = [text for text, _ in Start.problems(settings)]

    assert "The station's web server cannot start: no-such-vxl-server is not a program here." in problems


def test_a_file_without_a_station_or_nodes_runs_nothing(tmp_path: Path) -> None:
    (tmp_path / "voxel.yaml").write_text(f"schema_version: 1\nid: {ID}\n")

    result = vxl(tmp_path, "start")

    assert result.returncode == 0
    assert "Nothing runs here." in result.stderr


def _web(server: ServerSettings, tmp_path: Path) -> list[str]:
    """The `--web` part of the server's command."""
    station = StationSettings(name="scope", server=server)
    settings = VoxelSettings(id=ID, station=station)
    service = SimpleNamespace(url="http://127.0.0.1:5600/api/stations/s")
    service.station = SimpleNamespace(records=SimpleNamespace(path=tmp_path / "records.sqlite3"))
    command = list(Start(toolkit(), settings, debug=False)._server(cast("Any", service), station)._command)
    return command[command.index("--web") :][:2] if "--web" in command else []


def test_the_server_gets_the_built_app_unless_the_settings_name_another(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    built = tmp_path / "static"
    monkeypatch.setattr(service_module, "BUILT_APP", built)

    not_built = _web(ServerSettings(), tmp_path)
    built.mkdir()
    (built / "index.html").write_text("<html></html>")
    from_package = _web(ServerSettings(), tmp_path)
    from_settings = _web(ServerSettings(web=tmp_path / "other"), tmp_path)

    assert not_built == []
    assert from_package == ["--web", str(built)]
    assert from_settings == ["--web", str(tmp_path / "other")]


def test_a_node_runs_as_a_child_of_vxl_start_at_its_address() -> None:
    node = NodeSettings(address="tcp://127.0.0.1:5755")
    settings = VoxelSettings(id=ID, nodes={"camera_2": node})

    command = list(Start(toolkit(), settings, debug=True)._node("camera_2", node)._command)

    assert command[1:] == ["-m", "vxl.cli.start", "camera_2", "tcp://127.0.0.1:5755", "1"]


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
