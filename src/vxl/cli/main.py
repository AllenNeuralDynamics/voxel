"""`vxl`: the root command and --version, and every error printed the vxl way. Each command lives in its own file
with its own Typer app, as Typer's docs show: a group (`vxl setup …`) or a single command (`vxl check`).

A command's file is imported only when that command runs (Click's "lazily loading subcommands"), so each file imports
what it needs at its top."""

import importlib
from importlib.metadata import version
from typing import Annotated, Any

import typer
from vxlib.issues import error_chain

from vxl.cli import kit
from vxl.cli.kit import CommandError, Group, toolkit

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


kit.NAME = "Voxel"
kit.LOGO = (("▀", "#22CC75"), ("▄", "#CCB222"), ("▀", "#CC2250"))  # web/kit VoxelLogo: green, yellow below, red
kit.DOCS = "https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/index.md"

app = typer.Typer(
    cls=Vxl,
    invoke_without_command=True,
    context_settings={"help_option_names": ["-h", "--help"]},
    epilog="""
        vxl setup  # Set up this computer, or change it
        vxl instrument  # Choose an instrument, or add one
        vxl start  # Start what voxel.yaml says
    """,
)


def show_version(value: bool) -> None:
    if value:
        toolkit().print(f"vxl {version('vxl')}")
        raise typer.Exit


@app.callback()
def root(
    ctx: typer.Context,
    _version: Annotated[
        bool, typer.Option("--version", callback=show_version, is_eager=True, help="Show Voxel's version")
    ] = False,
) -> None:
    """Light sheet microscopy configuration, orchestration, and acquisition"""
    kit.COMMAND = ctx.invoked_subcommand
    if ctx.invoked_subcommand is None:  # a bare vxl shows its help, as -h does
        typer.echo(ctx.get_help())
        raise typer.Exit


def main() -> None:
    ui = toolkit()
    try:
        code = app(prog_name="vxl", standalone_mode=False)
    except CommandError as stop:
        ui.print(str(stop), mark="error", cause=error_chain(stop)[1:], detail=stop.hint)
        raise SystemExit(stop.code) from None
    except typer.TyperException as error:  # Click's errors; a usage error (exit code 2) knows its command
        hint = getattr(error, "hint", None)
        if error.exit_code == 2 and not hint:
            ctx = getattr(error, "ctx", None)
            hint = f"Run {ctx.command_path if ctx else 'vxl'} -h to see help"
        ui.print(error.format_message(), mark="error", detail=hint)
        raise SystemExit(error.exit_code) from None
    except typer.Abort:
        code = 130
    if code == 130:  # Typer turns Ctrl+C into exit code 130 itself (typer/core.py), so it comes back as the code
        ui.print("Cancelled.", mark="error")
    raise SystemExit(code or 0)
