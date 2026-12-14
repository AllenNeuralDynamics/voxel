"""`vxl start`: start what voxel.yaml says, a station (with its lab, or not) or nodes, and keep it running until
Ctrl+C.

It checks every part first: if 1 part cannot start, nothing starts, and it exits with 2. The station service and the lab
service run in this process. Each web server and each node run as child processes, so camera nodes do not share 1 GIL
and a crash stops only 1 part; a child that stops starts again. The station's server listens on this computer only,
and uplinks to its lab: the lab next to it, or the lab at the address in voxel.yaml."""

import asyncio
import contextlib
import logging
import shutil
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from importlib.metadata import version
from typing import Annotated

import typer
from rich.padding import Padding
from rich_toolkit import RichToolkit
from vxl_core.machine import load_voxel_env, voxel_home

from vxl.cli import computer, kit
from vxl.cli.instrument import check_instrument, instrument_folder, instrument_names
from vxl.cli.kit import GRAY, Command, CommandError, Style, grid, toolkit
from vxl.cli.lab import ask_lab
from vxl.cli.logging import configure_logging
from vxl.settings import LabSettings, NodeSettings, VoxelSettings, station_dir
from vxl.web.station import BUILT_APP, DEFAULT_PORT, StationService

app = typer.Typer(add_completion=False)  # vxl itself has the completion options


@app.command(
    cls=Command,
    epilog="""
        vxl start  # Start what voxel.yaml says
        vxl start --debug  # The same, with debug messages
    """,
)
def start(debug: Annotated[bool, typer.Option("--debug", help="Log debug messages of every part")] = False) -> None:
    """Start what voxel.yaml says: a station, a lab, or nodes.

    Runs until Ctrl+C. Checks every part first: if 1 part cannot start, nothing starts, and it exits with 2."""
    load_voxel_env()
    settings = computer.settings()
    with toolkit() as ui:
        ui.print_line()
        if isinstance(ui.style, Style):
            ui.console.print(ui.style.brand(f"Start {version('vxl')}"))
        ui.print_line()
        if not (settings.station or settings.nodes or isinstance(settings.lab, LabSettings)):
            ui.print("Nothing runs here.", mark="info")
            return
        if problems := Start.problems(settings):
            for text, hint in problems:
                ui.print(text, mark="error", detail=hint)
            raise typer.Exit(2)
        configure_logging(ui.console, logging.DEBUG if debug else logging.INFO)
        with contextlib.suppress(asyncio.CancelledError):  # SIGTERM or SIGHUP: every part stopped
            asyncio.run(Start(ui, settings, debug=debug).run())


class ChildProcess:
    """A program that `vxl start` keeps running. When it stops, it starts again after a wait that doubles up to
    :attr:`LONGEST_WAIT_S` while it stops early. With ``port``, it is ready once it takes connections there; without
    one, once it runs."""

    LONGEST_WAIT_S = 30.0
    STOP_WAIT_S = 5.0
    """How long a child has to stop after it is asked; then it is killed."""

    def __init__(self, ui: RichToolkit, name: str, command: Sequence[str], port: int | None = None) -> None:
        self._ui = ui
        self._name = name
        self._command = command
        self._port = port

    async def keep(self, ready: Callable[[], Awaitable[None]]) -> None:
        """Run the program until the task is cancelled; await ``ready`` each time it is ready."""
        wait = 1.0
        while True:
            if self._port is not None and computer.port_in_use(self._port):
                self._ui.print(
                    f"Port {self._port} is in use: {self._name} cannot start. Trying again in {wait:.0f} s.",
                    mark="warn",
                )
            else:
                started = time.monotonic()
                # stdin: a pipe that closes when vxl start ends, however it ends (see end_with_parent)
                process = await asyncio.create_subprocess_exec(*self._command, stdin=asyncio.subprocess.PIPE)
                try:
                    if await self._answers(process):
                        await ready()
                    code = await process.wait()
                finally:
                    await self._stop(process)
                if time.monotonic() - started > self.LONGEST_WAIT_S:
                    wait = 1.0
                self._ui.print(
                    f"{self._name} stopped (exit code {code}). Starting it again in {wait:.0f} s.", mark="warn"
                )
            await asyncio.sleep(wait)
            wait = min(wait * 2, self.LONGEST_WAIT_S)

    async def _stop(self, process: asyncio.subprocess.Process) -> None:
        """Ask the program to stop, and kill it when it has not stopped after :attr:`STOP_WAIT_S`."""
        if process.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(asyncio.shield(process.wait()), self.STOP_WAIT_S)
        except TimeoutError:
            self._ui.print(f"{self._name} did not stop in {self.STOP_WAIT_S:.0f} s: killed it.", mark="warn")
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    async def _answers(self, process: asyncio.subprocess.Process) -> bool:
        """Wait until the program takes connections on its port. False when it stops before that."""
        while process.returncode is None:
            if self._port is None:
                return True
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", self._port)
            except OSError:
                await asyncio.sleep(0.1)
                continue
            writer.close()
            return True
        return False


class Start:
    """1 run of `vxl start`: the station service in this process, and a child process for its web server, which runs the
    lab, and for each node."""

    def __init__(self, ui: RichToolkit, settings: VoxelSettings, *, debug: bool) -> None:
        self._ui = ui
        self._settings = settings
        self._debug = debug
        self._shown = False

    @staticmethod
    def problems(settings: VoxelSettings) -> list[tuple[str, str | None]]:
        """Why a part cannot start, with what to do; empty when every part can."""
        found: list[tuple[str, str | None]] = []
        server = settings.server
        if settings.station is not None or isinstance(settings.lab, LabSettings):
            if (command := server.command) and not shutil.which(command):
                found.append((f"The web server cannot start: {command} is not a program here.", None))
            if computer.port_in_use(server.port):
                found.append((f"Port {server.port} of the web server is in use.", None))
        if settings.station is not None and computer.port_in_use(DEFAULT_PORT):
            found.append(
                (f"Port {DEFAULT_PORT} of the station service is in use: is this station running already?", None)
            )
        for node, entry in (settings.nodes or {}).items():
            if host := computer.host_missing(entry.address):
                found.append((f"{node} cannot start: {host} is not an address of this computer now.", None))
            elif not computer.port_free(port := computer.port_of(entry.address)):
                found.append(
                    (
                        f"{node} cannot start: port {port} or {port + 1} is in use.",
                        "A node uses its port and the next one",
                    )
                )
        return found

    async def run(self) -> None:
        """Run every part until the task is cancelled or the program is told to end, then stop the children and close
        the station."""
        task = asyncio.current_task()
        if task is not None and sys.platform != "win32":  # Ctrl+C cancels the task already
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGTERM, task.cancel)
            loop.add_signal_handler(signal.SIGHUP, task.cancel)
        kept: list[tuple[ChildProcess, Callable[[], Awaitable[None]]]] = []
        for node, entry in (self._settings.nodes or {}).items():
            kept.append((self._node(node, entry), self._node_ready))
            self._ui.print(f"Node {node}", mark="done", detail=entry.address)
        if self._settings.nodes:
            self._ui.print_line()
            self._ui.print("Waiting for a station. Press Ctrl+C to stop.", mark="info")
        async with contextlib.AsyncExitStack() as stack:
            service = None
            if self._settings.station is not None:
                service = await stack.enter_async_context(StationService(self._settings))
            if service is not None or isinstance(self._settings.lab, LabSettings):
                kept.append((self._server(service), self._server_ready))
            await asyncio.gather(*(child.keep(ready) for child, ready in kept))

    def _node(self, node: str, entry: NodeSettings) -> ChildProcess:
        command = [sys.executable, "-m", "vxl_core.devices.node", node, entry.address, "1" if self._debug else "0"]
        return ChildProcess(self._ui, f"Node {node}", command)

    def _server(self, service: StationService | None) -> ChildProcess:
        """The 1 web server of this computer, and its flags, which are the same for every server program. It runs the
        lab of ``voxel.yaml``, or uplinks the station to its lab on another computer. It listens at ``server.host``:
        the lab network, or this computer only. The web app is the folder that ``server.web`` names, or else the built
        station app, when it is there."""
        settings = self._settings.server
        program = [settings.command] if settings.command else [sys.executable, "-m", "vxl.web.server"]
        flags = ["--stations", str(station_dir(self._settings.id).parent)]
        flags += ["--port", str(settings.port), "--host", str(settings.host)]
        if service is not None:
            flags += ["--station", service.url, "--data", str(self._settings.machine.store)]
        web = settings.web or (BUILT_APP if (BUILT_APP / "index.html").is_file() else None)
        if web is not None:
            flags += ["--web", str(web)]
        return ChildProcess(self._ui, "The web server", program + flags, port=settings.port)

    @staticmethod
    async def _node_ready() -> None:
        """A node prints nothing more when it is ready: its line is printed when it starts."""

    async def _server_ready(self) -> None:
        port = self._settings.server.port
        if self._shown:
            self._ui.print(f"The web server runs again at http://localhost:{port}", mark="info")
            return
        self._shown = True
        rows = grid(GRAY, "")
        rows.add_row("Local", f"http://localhost:{port}")
        if self._settings.server.on_network:
            for index, host in enumerate(computer.network_hosts()):
                rows.add_row("Network" if index == 0 else "", f"http://{host}:{port}")
        if (station := self._settings.station) is not None:
            rows.add_row("Station", station.name)
            rows.add_row("Instruments", self._instruments())
        if (lab := await asyncio.to_thread(self._lab_row)) is not None:  # a slow lab must not hold up the station
            rows.add_row("Lab", lab)
        rows.add_row("Folder", kit.called(voxel_home()))
        if station is not None:
            rows.add_row("Data", kit.called(self._settings.machine.store))
        self._ui.print("Running", mark="done")
        self._ui.print(Padding(rows, (0, 0, 0, 2)))
        self._ui.print_line()
        self._ui.print("Press Ctrl+C to stop.", mark="info")

    def _lab_row(self) -> str | None:
        """The lab of this computer with its number of stations, or the address of the lab it uplinks to."""
        lab = self._settings.lab
        if not isinstance(lab, LabSettings):
            return lab
        try:
            count = len(ask_lab("GET", "/stations")["items"])
        except CommandError:
            return lab.name
        return f"{lab.name}, {count} station{'' if count == 1 else 's'}"

    @staticmethod
    def _instruments() -> str:
        """How many instruments the station has, and how many can open."""
        names = instrument_names()
        if not names:
            return "none yet: vxl instrument add"
        passing = sum(check_instrument(instrument_folder(name))[0] for name in names)
        if passing == len(names):
            return f"{len(names)}, all can open"
        return f"{len(names)} ({passing} can open)"
