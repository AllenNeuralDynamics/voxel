"""`vxl check`: check voxel.yaml and, on a station, every instrument."""

import importlib
from pathlib import Path
from typing import Any

import typer
from vxlib.cli import GRAY, Command, Json, grid, toolkit
from vxlib.issues import Level

from vxl_app.cli import computer
from vxl_app.settings import ComputerRole, HubComputer, HubSettings, StationComputer, VoxelSettings
from vxlib import cli

app = typer.Typer(add_completion=False)  # vxl itself has the completion options

ROLE_WORDS = {ComputerRole.STATION: "A station", ComputerRole.HUB: "A hub", ComputerRole.NODES: "Nodes"}


@app.command(
    cls=Command,
    epilog="""
        vxl check  # Check voxel.yaml and every instrument
        vxl check --json  # The same, as JSON for a script
    """,
)
def check(json: Json = False) -> None:
    """Check voxel.yaml and every instrument of the station.

    Exits with 1 when a file has a problem that stops it from opening."""
    settings, found = computer.parse_settings(computer.settings_text())
    with toolkit(json=json) as ui:
        targets: list[tuple[Path, bool, list[Any]]] = [(VoxelSettings.path(), settings is not None, found)]
        if isinstance(settings, StationComputer):
            instrument = importlib.import_module("vxl_app.cli.instrument")  # only a station has its parts installed
            with ui.progress("Checking instruments…", transient=True):
                folders = [instrument.instrument_folder(name) for name in instrument.instrument_names()]
                targets += [(folder, *instrument.check_instrument(folder)) for folder in folders]
        if json:
            ui.output(report(targets))
        else:
            show(ui, settings, targets)
    if not all(ok for _, ok, _ in targets):
        raise typer.Exit(1)


def report(targets: list[tuple[Path, bool, list[Any]]]) -> dict[str, Any]:
    """The JSON of `vxl check --json`: whether every file can open, and each file's problems."""
    return {
        "ok": all(ok for _, ok, _ in targets),
        "targets": [
            {
                "path": str(path),
                "ok": ok,
                "violations": [
                    {"code": getattr(p, "code", None), "msg": p.msg, "loc": list(p.loc), "level": level(p)}
                    for p in found
                ],
            }
            for path, ok, found in targets
        ],
    }


def level(problem: Any) -> str:
    """A problem's level by name; a YAML or schema problem is an error."""
    return getattr(problem, "level", Level.ERROR).name.lower()


def show(ui: Any, settings: Any, targets: list[tuple[Path, bool, list[Any]]]) -> None:
    (path, _, found), *instruments = targets
    if settings is None:
        cli.problems(ui, path, found)
        return
    if found:
        cli.problems(ui, path, found, warnings=True)
    else:
        ui.print(f"{cli.called(path)} is fine", mark="done")
    rows = grid(GRAY, "")
    rows.add_row("Runs", ROLE_WORDS[settings.role])
    if isinstance(settings, StationComputer):
        rows.add_row("Station", settings.station.name)
    if isinstance(settings, StationComputer | HubComputer):
        rows.add_row("Hub", settings.hub.name if isinstance(settings.hub, HubSettings) else settings.hub.address)
    cli.indented(ui, rows)
    if isinstance(settings, StationComputer) and not instruments:
        ui.print("No instruments yet.", mark="info", detail="Run vxl instrument add to add one")
    for folder, ok, problems in instruments:
        if problems:
            cli.problems(ui, folder.stem, problems, warnings=ok)
        else:
            ui.print(f"{folder.stem} is valid", mark="done")
