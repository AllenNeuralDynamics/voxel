"""`vxl`: the root command and --version, a `cli.App` that prints every error the vxl way. Each command lives in its
own file with its own Typer app, as Typer's docs show: a group (`vxl setup …`) or a single command (`vxl check`).

A command's file is imported only when that command runs (Click's "lazily loading subcommands"), so each file imports
what it needs at its top."""

import importlib
from typing import Any, NoReturn

import typer
from vxlib.cli import Group

from vxlib import cli

COMMANDS = {
    "setup": "vxl.cli.setup",
    "check": "vxl.cli.check",
    "start": "vxl.cli.start",
    "instrument": "vxl.cli.instrument",
    "devices": "vxl.cli.devices",
    "lab": "vxl.cli.lab",
}
"""Each command, in the order --help lists them (the order a person uses them), and the module whose ``app`` it is."""

_loaded: dict[str, Any] = {}


class Vxl(Group):
    """The root command. It imports a command's module the first time it needs that command."""

    def list_commands(self, ctx: Any) -> list[str]:  # Any: Click's Context, which Typer keeps private
        return [*COMMANDS, *(name for name in super().list_commands(ctx) if name not in COMMANDS)]

    def get_command(self, ctx: Any, cmd_name: str) -> Any:
        if cmd_name not in COMMANDS:
            return super().get_command(ctx, cmd_name)
        if cmd_name not in _loaded:
            command = typer.main.get_command(importlib.import_module(COMMANDS[cmd_name]).app)
            command.name = cmd_name
            _loaded[cmd_name] = command
        return _loaded[cmd_name]


app = cli.App(
    "vxl",
    package="vxl",
    cls=Vxl,
    invoke_without_command=True,
    epilog="""
        vxl setup  # Set up this computer, or change it
        vxl instrument  # Choose an instrument, or add one
        vxl start  # Start what voxel.yaml says
    """,
)


@app.callback()
def root(ctx: typer.Context, _version: cli.Version = False) -> None:
    """Light sheet microscopy configuration, orchestration, and acquisition"""
    if ctx.invoked_subcommand is None:  # a bare vxl shows its help, as -h does
        typer.echo(ctx.get_help())
        raise typer.Exit


def main() -> NoReturn:
    app.run()
