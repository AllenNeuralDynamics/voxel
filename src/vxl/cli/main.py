"""The ``vxl`` command: its subcommands are ``station``, ``instrument``, ``node`` and ``devices``."""

from importlib.metadata import version
from typing import Annotated

import typer

from .devices.shell import DevicesCommands
from .instrument import InstrumentCommands
from .node import NodeCommands
from .station import StationCommands


class VxlCommands:
    """The ``vxl`` command, with a command class for each of its subcommands."""

    DOCS = "https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/index.md"

    def __init__(self) -> None:
        self.app = typer.Typer(
            help="Set up and run Voxel microscopes.",
            epilog=f"Docs: {self.DOCS}",
            no_args_is_help=True,
            rich_markup_mode="markdown",
        )
        self.app.callback()(self.options)
        for commands in (StationCommands(), InstrumentCommands(), NodeCommands(), DevicesCommands()):
            self.app.add_typer(commands.app)

    @staticmethod
    def show_version(value: bool) -> None:
        """Print the version and exit, when ``--version`` is given."""
        if value:
            typer.echo(f"vxl {version('vxl')}")
            raise typer.Exit

    def options(
        self,
        show_version: Annotated[
            bool, typer.Option("--version", help="Show Voxel's version and exit.", is_eager=True, callback=show_version)
        ] = False,
    ) -> None:
        """Set up and run Voxel microscopes."""


app = VxlCommands().app


def main() -> None:
    app(prog_name="vxl")
