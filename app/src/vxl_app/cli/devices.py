"""`vxl devices`: open devices from an instrument's rig.yaml, or from a loose rig file, and try them in a Python shell.
The shell itself is in console.py."""

from pathlib import Path
from typing import Annotated

import typer
from vxlib.cli import Command, CommandError, NoInput, interactive, toolkit

from vxl_app.cli.console import try_devices
from vxl_app.cli.instrument import complete_name, instrument_folder, instrument_names, pick_instrument
from vxlib import cli

app = typer.Typer(add_completion=False)  # vxl itself has the completion options


@app.command(
    cls=Command,
    epilog="""
        vxl devices  # Ask which instrument, then open the shell
        vxl devices demo camera  # Open demo's camera
        vxl devices ./rig.yaml  # Open the shell on a loose rig file
    """,
)
def devices(
    name: Annotated[
        str | None,
        typer.Argument(
            metavar="NAME",
            help="An instrument, or a path to a rig file; leave out to choose",
            autocompletion=complete_name,
        ),
    ] = None,
    devices: Annotated[list[str] | None, typer.Argument(metavar="DEVICES", help="Devices to open at the start")] = None,
    no_input: NoInput = False,
) -> None:
    """Try devices from a rig file, without the rest of the instrument.

    NAME is an instrument of this station, or a path to a rig file: a path always has a / or a dot, and a name never
    does. Asks which instrument when NAME is left out. In the shell, type rig to see the devices and tools."""
    person = interactive(no_input)
    rig = None if name is None else rig_of(name)
    with toolkit(logo=person) as ui:
        if rig is None:
            name = pick_instrument(ui, person)
            rig = rig_of(name)
        if not try_devices(ui, rig, devices or [], f"vxl devices {name}"):
            raise typer.Exit(1)


def rig_of(name: str) -> Path:
    """The rig file NAME means: a path, or an instrument's rig.yaml."""
    if "/" in name or "." in name:
        if not (path := Path(name).expanduser()).is_file():
            raise CommandError(f"No file {cli.called(path)}")
        return path
    if name not in instrument_names():
        raise CommandError(f"No instrument '{name}'", "Run vxl instrument to see them")
    return instrument_folder(name) / "rig.yaml"
