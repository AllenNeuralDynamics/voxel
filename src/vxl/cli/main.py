"""`vxl`: the root command and --version, and every error printed the vxl way. Each command lives in its own file
with its own Typer app, as Typer's docs show: a group joins with a name (`vxl setup …`), a single command without
one (`vxl check`)."""

from importlib.metadata import version
from typing import Annotated, Any

import typer

from . import check, devices, instrument, setup, start
from .kit import style
from .kit.ask import CommandError
from .kit.style import Group, toolkit


class Vxl(Group):
    """The root command. --help lists its commands in the order a person uses them; Typer alone puts the command
    groups last. A command not named here still shows, at the end."""

    ORDER = ("setup", "check", "start", "instrument", "devices")

    def list_commands(self, ctx: Any) -> list[str]:  # Any: Click's Context, which Typer keeps private
        found = super().list_commands(ctx)
        return [name for name in self.ORDER if name in found] + [name for name in found if name not in self.ORDER]


style.NAME = "Voxel"
style.LOGO = (("▀", "#22CC75"), ("▄", "#CCB222"), ("▀", "#CC2250"))  # web/kit VoxelLogo: green, yellow below, red
style.DOCS = "https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/index.md"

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
app.add_typer(setup.app, name="setup")
app.add_typer(check.app)
app.add_typer(start.app)
app.add_typer(instrument.app, name="instrument")
app.add_typer(devices.app)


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
    style.COMMAND = ctx.invoked_subcommand
    if ctx.invoked_subcommand is None:  # a bare vxl shows its help, as -h does
        typer.echo(ctx.get_help())
        raise typer.Exit


def main() -> None:
    ui = toolkit()
    try:
        code = app(prog_name="vxl", standalone_mode=False)
    except CommandError as stop:
        ui.print(str(stop), mark="error", detail=stop.hint)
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
