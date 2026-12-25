"""`vxl start`: start what voxel.yaml says, a station, a hub or nodes, and keep it running until Ctrl+C.

It checks every part first: if 1 part cannot start, nothing starts, and it exits with 2. The station service runs in
this process. The web server and each node run as child processes, so camera nodes do not share 1 GIL and a crash
stops only 1 part; a child that stops starts again. The web server takes all from voxel.yaml, so it can also start by
itself, such as a system service: when a Voxel server of the same version answers at its port already, `vxl start`
uses that one and starts none.

A command's file must import with any install option, so the parts of only 1 role are imported when it starts."""

import asyncio
import contextlib
import importlib
import logging
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from importlib import metadata
from typing import Annotated, Any

import typer
from rich.padding import Padding
from rich_toolkit import RichToolkit
from vxlib.cli import GRAY, Command, CommandError, grid, toolkit
from vxlib.domain.machine import load_voxel_env, station_dir, voxel_home
from vxlib.sqlite import DatabaseReader, WrongFileError

from vxl_app.cli import computer
from vxl_app.cli.logging import configure_logging
from vxl_app.db.base import RECORDS
from vxl_app.hub.db import HUB_RECORDS_SCHEMA, hub_records_path
from vxl_app.settings import (
    STATION_SERVICE_PORT,
    HubAddress,
    HubComputer,
    HubSettings,
    NodesComputer,
    NodeSettings,
    StationComputer,
)
from vxl_app.station.db import RECORDS_SCHEMA
from vxlib import cli

app = typer.Typer(add_completion=False)  # vxl itself has the completion options


@app.command(
    cls=Command,
    epilog="""
        vxl start  # Start what voxel.yaml says
        vxl start --debug  # The same, with debug messages
    """,
)
def start(debug: Annotated[bool, typer.Option("--debug", help="Log debug messages of every part")] = False) -> None:
    """Start what voxel.yaml says: a station, a hub, or nodes.

    Runs until Ctrl+C. Checks every part first: if 1 part cannot start, nothing starts, and it exits with 2."""
    load_voxel_env()
    settings = computer.settings()
    with toolkit(logo=True, title="Start") as ui:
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


def _part(module: str) -> Any:
    """A module of the part of vxl that 1 role installs, imported when that role starts."""
    return importlib.import_module(module)


def _incompatible_databases(settings: StationComputer | HubComputer) -> list[str]:
    """Check the server's files before starting any part. Restarting a child cannot fix a format mismatch."""
    files = [("Hub", hub_records_path(settings), HUB_RECORDS_SCHEMA)]
    if isinstance(settings, StationComputer):
        folder = station_dir(settings.id)
        outbox = _part("vxl_app.server.outbox")
        files.append(("Station", folder / RECORDS, RECORDS_SCHEMA))
        files.append(("Outbox", folder / outbox.HUB_OUTBOX, outbox.HUB_OUTBOX_SCHEMA))
    incompatible = []
    for name, path, schema in files:
        try:
            with DatabaseReader(path, schema) as reader, reader.snapshot():
                pass  # Opening a read-only snapshot checks the file without creating it.
        except FileNotFoundError:
            continue  # The writer initializes a missing or empty file.
        except WrongFileError:
            incompatible.append(f"{name:<7}  {cli.short(path)}")
    return incompatible


class Start:
    """1 run of `vxl start`: the station service in this process, and a child process for the web server, which runs
    the hub, and for each node."""

    def __init__(
        self, ui: RichToolkit, settings: StationComputer | HubComputer | NodesComputer, *, debug: bool
    ) -> None:
        self._ui = ui
        self._settings = settings
        self._debug = debug
        self._shown = False

    @staticmethod
    def problems(settings: StationComputer | HubComputer | NodesComputer) -> list[tuple[str, str | None]]:
        """Why a part cannot start, with what to do; empty when every part can."""
        if option := computer.not_installed(settings.role):
            return [(f"voxel.yaml runs {settings.role}, and {option} is not installed here.", f"Install {option}")]
        found: list[tuple[str, str | None]] = []
        if not isinstance(settings, NodesComputer):
            port, ours = settings.server.port, metadata.version("vxl-app")
            running = computer.voxel_server(port)
            if running is not None and isinstance(settings, HubComputer):
                found.append((f"The web server of this hub runs already, at port {port}.", None))
            elif running not in (None, ours):
                hint = "Update one of them, or stop that server"
                found.append((f"The web server at port {port} runs Voxel {running}, and this is {ours}.", hint))
            elif running is None and computer.port_in_use(port):
                found.append((f"Port {port} of the web server is in use.", None))
            if isinstance(settings, StationComputer) and computer.port_in_use(STATION_SERVICE_PORT):
                text = f"Port {STATION_SERVICE_PORT} of the station service is in use: is this station running already?"
                found.append((text, None))
            if incompatible := _incompatible_databases(settings):
                hint = "Use a matching Voxel version or run vxl setup with a new VOXEL_HOME."
                found.append(("Incompatible database format", "\n  ".join([*incompatible, hint])))
            return found
        for node, entry in settings.nodes.items():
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
        settings = self._settings
        if isinstance(settings, NodesComputer):
            for node, entry in settings.nodes.items():
                kept.append((self._node(node, entry), self._node_ready))
                self._ui.print(f"Node {node}", mark="done", detail=entry.address)
            self._ui.print_line()
            self._ui.print("Waiting for a station. Press Ctrl+C to stop.", mark="info")
        async with contextlib.AsyncExitStack() as stack:
            if not isinstance(settings, NodesComputer):
                if isinstance(settings, StationComputer):
                    await stack.enter_async_context(_part("vxl_app.station.service").StationService(settings))
                if computer.voxel_server(settings.server.port) is None:
                    kept.append((self._server(settings), partial(self._server_ready, settings)))
                else:  # a server that started by itself serves this station
                    await self._server_ready(settings)
            await asyncio.gather(*(child.keep(ready) for child, ready in kept), asyncio.Event().wait())

    def _node(self, node: str, entry: NodeSettings) -> ChildProcess:
        command = [sys.executable, "-m", "vxl.devices.node", node, entry.address, "1" if self._debug else "0"]
        return ChildProcess(self._ui, f"Node {node}", command)

    def _server(self, settings: StationComputer | HubComputer) -> ChildProcess:
        """The built-in web server of this computer. It takes no flags: it reads ``voxel.yaml`` and the Voxel home
        (:func:`vxl_app.server.app.serve`)."""
        command = [sys.executable, "-m", "vxl_app.server"]
        return ChildProcess(self._ui, "The web server", command, port=settings.server.port)

    @staticmethod
    async def _node_ready() -> None:
        """A node prints nothing more when it is ready: its line is printed when it starts."""

    async def _server_ready(self, settings: StationComputer | HubComputer) -> None:
        port = settings.server.port
        if self._shown:
            self._ui.print(f"The web server runs again at http://localhost:{port}", mark="info")
            return
        self._shown = True
        rows = grid(GRAY, "")
        rows.add_row("Local", f"http://localhost:{port}")
        if settings.server.on_network:
            for index, host in enumerate(computer.network_hosts()):
                rows.add_row("Network" if index == 0 else "", f"http://{host}:{port}")
        if isinstance(settings, StationComputer):
            rows.add_row("Station", settings.station.name)
            rows.add_row("Instruments", self._instruments())
        rows.add_row(
            "Hub", await asyncio.to_thread(self._hub_row, settings.hub)
        )  # a slow hub must not hold up the station
        rows.add_row("Folder", cli.called(voxel_home()))
        if isinstance(settings, StationComputer):
            rows.add_row("Data", cli.called(settings.machine.store))
        self._ui.print("Running", mark="done")
        self._ui.print(Padding(rows, (0, 0, 0, 2)))
        self._ui.print_line()
        self._ui.print("Press Ctrl+C to stop.", mark="info")

    @staticmethod
    def _hub_row(hub: HubSettings | HubAddress) -> str:
        """The name of this computer's hub with its number of stations, or the address of the hub that it uplinks to."""
        if isinstance(hub, HubAddress):
            return hub.address
        try:
            count = len(_part("vxl_app.cli.hub").ask_hub("GET", "/stations")["items"])
        except CommandError:
            return hub.name
        return f"{hub.name}, {count} station{'' if count == 1 else 's'}"

    @staticmethod
    def _instruments() -> str:
        """How many instruments the station has, and how many can open."""
        instrument = _part("vxl_app.cli.instrument")
        names = instrument.instrument_names()
        if not names:
            return "none yet: vxl instrument add"
        passing = sum(instrument.check_instrument(instrument.instrument_folder(name))[0] for name in names)
        if passing == len(names):
            return f"{len(names)}, all can open"
        return f"{len(names)} ({passing} can open)"
