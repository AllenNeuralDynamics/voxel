"""`vxl start`: start what voxel.yaml says, a station or nodes, and keep it running until Ctrl+C.

It checks every part first: if 1 part cannot start, nothing starts, and it exits with 2. The station service runs in
this process. The station's web server and each node run as child processes, so camera nodes do not share 1 GIL and a
crash stops only 1 part; a child that stops starts again.

Run as a module (``python -m vxl.cli.start <node> <address> <debug>``), it is a node child."""

import asyncio
import contextlib
import functools
import ipaddress
import logging
import shutil
import signal
import socket
import sys
import time
from collections.abc import Callable, Sequence
from importlib.metadata import version
from typing import TYPE_CHECKING, Annotated

import typer
from rich.padding import Padding
from rich_toolkit import RichToolkit

from vxl._utils.logging import configure_logging
from vxl.settings import NodeSettings, StationSettings, VoxelSettings, load_voxel_env, voxel_home

from . import checks, files
from .instrument import check_instrument, instrument_folder, instrument_names
from .kit import display
from .kit.style import GRAY, Command, Style, grid, toolkit

if TYPE_CHECKING:
    from vxl.web.station.service import StationService

app = typer.Typer()


@app.command(
    cls=Command,
    epilog="""
        vxl start  # Start what voxel.yaml says
        vxl start --debug  # The same, with debug messages
    """,
)
def start(debug: Annotated[bool, typer.Option("--debug", help="Log debug messages of every part")] = False) -> None:
    """Start what voxel.yaml says: a station or nodes.

    Runs until Ctrl+C. Checks every part first: if 1 part cannot start, nothing starts, and it exits with 2."""
    load_voxel_env()
    settings = files.read_file()
    with toolkit() as ui:
        ui.print_line()
        if isinstance(ui.style, Style):
            ui.console.print(ui.style.brand(f"Start {version('vxl')}"))
        ui.print_line()
        if not (settings.station or settings.nodes):
            ui.print("Nothing runs here.", mark="info")
            return
        if problems := Start.problems(settings):
            for text, hint in problems:
                ui.print(text, mark="error", detail=hint)
            raise typer.Exit(2)
        configure_logging(level=logging.DEBUG if debug else logging.INFO)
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

    async def keep(self, ready: Callable[[], None]) -> None:
        """Run the program until the task is cancelled; call ``ready`` each time it is ready."""
        wait = 1.0
        while True:
            if self._port is not None and checks.port_in_use(self._port):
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
                        ready()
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
    """1 run of `vxl start`: the station service in this process, and a child process for its web server and for each
    node."""

    def __init__(self, ui: RichToolkit, settings: VoxelSettings, *, debug: bool) -> None:
        self._ui = ui
        self._settings = settings
        self._debug = debug
        self._shown = False

    @staticmethod
    def problems(settings: VoxelSettings) -> list[tuple[str, str | None]]:
        """Why a part cannot start, with what to do; empty when every part can."""
        found: list[tuple[str, str | None]] = []
        if (station := settings.station) is not None:
            try:
                from vxl.web.station.service import DEFAULT_PORT
            except ModuleNotFoundError as error:  # a package of the web extra
                if (error.name or "vxl").partition(".")[0] == "vxl":
                    raise
                hint = "Run pip install 'vxl[web]' to install it"
                return [(f"The station needs the web extra: {error.name} is missing.", hint)]
            if (command := station.server.command) and not shutil.which(command):
                found.append((f"The station's web server cannot start: {command} is not a program here.", None))
            if checks.port_in_use(DEFAULT_PORT):
                found.append(
                    (f"Port {DEFAULT_PORT} of the station service is in use: is this station running already?", None)
                )
            if checks.port_in_use(station.server.port):
                found.append((f"Port {station.server.port} of the station's web server is in use.", None))
        for node, entry in (settings.nodes or {}).items():
            if host := checks.host_missing(entry.address):
                found.append((f"{node} cannot start: {host} is not an address of this computer now.", None))
            elif not checks.port_free(port := checks.port_of(entry.address)):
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
        kept: list[tuple[ChildProcess, Callable[[], None]]] = []
        for node, entry in (self._settings.nodes or {}).items():
            kept.append((self._node(node, entry), lambda: None))
            self._ui.print(f"Node {node}", mark="done", detail=entry.address)
        if self._settings.nodes:
            self._ui.print_line()
            self._ui.print("Waiting for a station. Press Ctrl+C to stop.", mark="info")
        async with contextlib.AsyncExitStack() as stack:
            if (station := self._settings.station) is not None:
                from vxl.web.station.service import StationService

                service = await stack.enter_async_context(StationService(self._settings))
                kept.append((self._server(service, station), functools.partial(self._server_ready, station)))
            await asyncio.gather(*(child.keep(ready) for child, ready in kept))

    def _node(self, node: str, entry: NodeSettings) -> ChildProcess:
        command = [sys.executable, "-m", __name__, node, entry.address, "1" if self._debug else "0"]
        return ChildProcess(self._ui, f"Node {node}", command)

    def _server(self, service: "StationService", station: StationSettings) -> ChildProcess:
        """The web server and its flags, which are the same for every server program. The web app is the folder that
        ``server.web`` names, or else the built station app, when it is there."""
        from vxl.web.station.service import BUILT_APP

        settings = station.server
        program = [settings.command] if settings.command else [sys.executable, "-m", "vxl.web.server"]
        flags = ["--upstream", service.url, "--port", str(settings.port)]
        flags += ["--records", str(service.station.records.path), "--data", str(self._settings.machine.store)]
        web = settings.web or (BUILT_APP if (BUILT_APP / "index.html").is_file() else None)
        if web is not None:
            flags += ["--web", str(web)]
        return ChildProcess(self._ui, "The web server", program + flags, port=settings.port)

    def _server_ready(self, station: StationSettings) -> None:
        port = station.server.port
        if self._shown:
            self._ui.print(f"The web server runs again at http://localhost:{port}", mark="info")
            return
        self._shown = True
        rows = grid(GRAY, "")
        rows.add_row("Local", f"http://localhost:{port}")
        for index, host in enumerate(self.network_hosts()):
            rows.add_row("Network" if index == 0 else "", f"http://{host}:{port}")
        rows.add_row("Folder", display.called(voxel_home()))
        rows.add_row("Data", display.called(self._settings.machine.store))
        rows.add_row("Instruments", self._instruments())
        self._ui.print(f"Station {station.name}", mark="done")
        self._ui.print(Padding(rows, (0, 0, 0, 2)))
        self._ui.print_line()
        self._ui.print("Press Ctrl+C to stop.", mark="info")

    @staticmethod
    def network_hosts() -> list[str]:
        """The names that other computers may reach this one by: its host name, then each of its IPv4 addresses that is
        neither loopback nor link-local."""
        found = [address for address in checks.addresses() if not ipaddress.ip_address(address).is_link_local]
        return [socket.gethostname(), *sorted(found)]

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


def serve_node(node: str, address: str, *, debug: bool) -> None:
    """A node child: rigup's node daemon, with logging set up (``python -m rigup.node`` sets up none). It stops as on
    Ctrl+C when vxl start ends, also when vxl start is killed."""
    from rigup.node import serve_node as serve

    from vxl.system import end_with_parent

    end_with_parent()
    serve(node, address, debug=debug)


if __name__ == "__main__":
    serve_node(sys.argv[1], sys.argv[2], debug=sys.argv[3] == "1")
