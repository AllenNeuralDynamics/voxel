"""``vxl station``: creating the station's ``station.yaml``, checking it and its instrument folders, and starting the
station service with its server."""

import asyncio
import contextlib
import errno
import inspect
import ipaddress
import logging
import signal
import socket
import sys
import time
from collections.abc import Sequence
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, TextIO
from uuid import UUID

import psutil
import typer
from pydantic import ValidationError
from rich.console import Console
from rich.text import Text
from vxlib.issues import Problem

from vxl._utils.logging import configure_logging
from vxl.instrument.folder import InstrumentFolder
from vxl.station.codes import StationIssueCode
from vxl.station.config import StationConfig
from vxl.station.errors import StationNotConfiguredError
from vxl.system import load_voxel_env

from .report import CheckedTarget, Terminal, write_report

if TYPE_CHECKING:
    from vxl.web.station.service import StationService


class StationCommands:
    """The ``vxl station`` command. Each method is 1 subcommand; its docstring is the subcommand's help."""

    DOCS = "https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/configuration/install-a-station.md"

    def __init__(self) -> None:
        self.app = typer.Typer(
            name="station",
            help="Set up and run this computer's station.",
            epilog=f"Docs: {self.DOCS}",
            no_args_is_help=True,
            rich_markup_mode="markdown",
        )
        self.app.command("init", epilog="Example: vxl station init my-microscope")(self.init)
        self.app.command("check", epilog="Example: vxl station check")(self.check)
        self.app.command("start", epilog="Example: vxl station start")(self.start)

    def init(
        self,
        name: Annotated[str, typer.Argument(metavar="NAME", help="The station's name, shown in the station app.")],
        station_id: Annotated[
            UUID | None, typer.Option("--id", help="A fixed station ID. Voxel makes a new one when it is left out.")
        ] = None,
    ) -> None:
        """Create the station's `station.yaml`.

        Writes `~/.voxel/station.yaml` with the station's name and ID. Run it once on each station computer. Exits
        with 2 when `station.yaml` exists already or the name is refused.
        """
        load_voxel_env()
        try:
            station = StationConfig.initialize(name, station_id=station_id)
        except (FileExistsError, ValidationError) as exc:
            Terminal.error(str(exc))
            raise typer.Exit(2) from None
        Terminal.done(
            Text.assemble(
                "Created station ", (station.name, "bold"), f" in {Terminal.short(StationConfig.station_dir())}"
            )
        )
        Terminal.next("vxl instrument create demo --template vxl_spim/z-step")

    def check(self, as_json: Annotated[bool, typer.Option("--json", help="Write the report as JSON.")] = False) -> None:
        """Check `station.yaml` and every instrument of the station.

        Reads the files without opening any device. Exits with 0 when all pass and 1 when something has problems.
        """
        load_voxel_env()
        targets = [self._check_station()]
        root = StationConfig.station_dir() / "instruments"
        for path in sorted(root.glob("*.voxel")) if root.is_dir() else []:
            folder = InstrumentFolder.read(path)
            targets.append(CheckedTarget(path, ok=folder.ok, findings=tuple(folder.problems)))
        write_report(targets, as_json=as_json, output=sys.stdout, nothing="Nothing to check.")
        if not all(target.ok for target in targets):
            raise typer.Exit(1)

    def start(
        self,
        headless: Annotated[
            bool, typer.Option("--headless", help="Start no web server, so the station has no windows.")
        ] = False,
    ) -> None:
        """Start the station service and its web server.

        Runs until it is stopped with Ctrl+C. Exits with 2 when there is no usable `station.yaml` or the web extra is
        missing, and with 3 when the station service's port is in use.
        """
        try:
            service: type[StationService] = import_module("vxl.web.station.service").StationService
        except ModuleNotFoundError as error:
            missing = error.name or "an optional dependency"
            if missing == "vxl" or missing.startswith("vxl."):
                raise
            Terminal.error(
                f"Unable to load optional web support because `{missing}` is missing. "
                "Install it with `uv sync --extra web` or `pip install 'vxl[web]'`."
            )
            raise typer.Exit(2) from None
        load_voxel_env()
        try:
            config = StationConfig.load()
        except (StationNotConfiguredError, ValidationError, ValueError) as error:
            Terminal.error(str(error))
            raise typer.Exit(2) from None
        configure_logging(level=logging.INFO)
        try:
            asyncio.run(StationRun(service, config, headless=headless, output=sys.stdout).run())
        except (KeyboardInterrupt, asyncio.CancelledError):
            return
        except OSError as error:
            if error.errno != errno.EADDRINUSE:
                raise
            Terminal.error(f"The port of the station service is in use: is this station running already? ({error})")
            raise typer.Exit(3) from None

    @staticmethod
    def _check_station() -> CheckedTarget:
        """Whether ``station.yaml`` loads."""
        path = StationConfig.config_path()
        try:
            StationConfig.load()
        except (StationNotConfiguredError, ValidationError, ValueError) as error:
            return CheckedTarget(
                path, ok=False, findings=(Problem(code=StationIssueCode.STATION_LOAD, msg=str(error)),)
            )
        return CheckedTarget(path, ok=True)


class StationRun:
    """1 run of ``vxl station start``: the station service in this process, and its server as a child process that is
    started again when it stops, after a wait that doubles up to :attr:`LONGEST_WAIT_S` while it stops early. With
    ``headless``, no server starts: the station runs with no windows."""

    LONGEST_WAIT_S = 30.0

    def __init__(
        self, service: "type[StationService]", config: StationConfig, *, headless: bool, output: TextIO
    ) -> None:
        self._service = service
        self._config = config
        self._headless = headless
        self._output = output
        self._console = Console(file=output, highlight=False, soft_wrap=True)
        self._shown = False

    async def run(self) -> None:
        """Run until the task is cancelled or the program is told to end, then stop the server and close the
        station."""
        task = asyncio.current_task()
        if task is not None and sys.platform != "win32":  # Ctrl+C cancels the task already
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGTERM, task.cancel)
            loop.add_signal_handler(signal.SIGHUP, task.cancel)
        async with self._service(self._config) as service:
            if self._headless:
                self.show()
                await asyncio.Event().wait()
            await self._keep_server(self._server_command(service))

    def _server_command(self, service: "StationService") -> list[str]:
        """The server program and its flags, which are the same for every server program. The web app is the folder
        that ``server.web`` names, or else the built app in the package of the service, when it is there."""
        settings = self._config.server
        program = [settings.command] if settings.command else [sys.executable, "-m", "vxl.web.server"]
        flags = ["--upstream", service.url, "--port", str(settings.port)]
        flags += ["--records", str(service.station.records.path), "--data", str(self._config.store)]
        web = settings.web or self._built_app()
        if web is not None:
            flags += ["--web", str(web)]
        return program + flags

    def _built_app(self) -> Path | None:
        """The built web app of the service: the ``static`` folder next to its module. ``None`` when it is not
        built."""
        folder = Path(inspect.getfile(self._service)).parent / "static"
        return folder if (folder / "index.html").is_file() else None

    async def _keep_server(self, command: Sequence[str]) -> None:
        port = self._config.server.port
        wait = 1.0
        while True:
            if self._taken(port):
                self._say(f"Port {port} is in use: the server cannot start. Trying again in {wait:.0f} s.")
            else:
                started = time.monotonic()
                process = await asyncio.create_subprocess_exec(*command)
                try:
                    if await self._answers(process, port):
                        if self._shown:
                            self._say(f"The server is running again at http://localhost:{port}")
                        else:
                            self.show()
                    code = await process.wait()
                finally:
                    if process.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            process.terminate()
                        await process.wait()
                if time.monotonic() - started > self.LONGEST_WAIT_S:
                    wait = 1.0
                self._say(f"The server stopped (exit code {code}). Starting it again in {wait:.0f} s.")
            await asyncio.sleep(wait)
            wait = min(wait * 2, self.LONGEST_WAIT_S)

    @staticmethod
    def _taken(port: int) -> bool:
        """Whether another program listens on ``port``."""
        try:
            socket.create_server(("", port)).close()
        except OSError:
            return True
        return False

    @staticmethod
    async def _answers(process: asyncio.subprocess.Process, port: int) -> bool:
        """Wait until the server takes connections on ``port``. Give back False when it stops before that."""
        while process.returncode is None:
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                await asyncio.sleep(0.1)
                continue
            writer.close()
            return True
        return False

    def show(self) -> None:
        """Write what the station is and where to find it: its addresses on this computer and on the network, its
        folder, its data and its instruments. A headless station has no addresses."""
        self._shown = True
        port = self._config.server.port
        rows: list[tuple[str, Text]] = []
        if not self._headless:
            rows.append(("Local", self._link(f"http://localhost:{port}")))
            for index, host in enumerate(self.network_hosts()):
                rows.append(("Network" if index == 0 else "", self._link(f"http://{host}:{port}")))
        rows.append(("Folder", Text(Terminal.short(StationConfig.station_dir()))))
        rows.append(("Data", Text(Terminal.short(self._config.store))))
        rows.append(("Instruments", Text(self._instruments())))
        width = max(len(label) for label, _ in rows)
        self._console.print()
        self._console.print(
            Text.assemble(("Voxel", "bold"), f" {version('vxl')} · station ", (self._config.name, "bold"))
        )
        self._console.print()
        for label, value in rows:
            self._console.print(Text.assemble("  ", (label.ljust(width), "bold"), "  ", value))
        self._console.print()
        self._console.print("Press Ctrl+C to stop.", style="dim")
        self._output.flush()

    @staticmethod
    def network_hosts() -> list[str]:
        """The names that other computers may reach this one by: its host name, then each of its IPv4 addresses that is
        neither loopback nor link-local."""
        addresses = [
            entry.address
            for entries in psutil.net_if_addrs().values()
            for entry in entries
            if entry.family == socket.AF_INET
            and not (ip := ipaddress.ip_address(entry.address)).is_loopback
            and not ip.is_link_local
        ]
        return [socket.gethostname(), *sorted(set(addresses))]

    @staticmethod
    def _link(url: str) -> Text:
        return Text(url, style=f"cyan link {url}")

    @staticmethod
    def _instruments() -> str:
        """How many instruments the station has, and how many pass their checks."""
        root = StationConfig.station_dir() / "instruments"
        folders = sorted(root.glob("*.voxel")) if root.is_dir() else []
        if not folders:
            return "none yet: vxl instrument create"
        passing = sum(InstrumentFolder.read(folder).ok for folder in folders)
        if passing == len(folders):
            return f"{len(folders)}, all pass their checks"
        return f"{len(folders)} ({passing} pass their checks)"

    def _say(self, text: str) -> None:
        """Write a line now, also when the output is a pipe or a file."""
        self._output.write(f"{text}\n")
        self._output.flush()


__all__ = ["StationCommands", "StationRun"]
