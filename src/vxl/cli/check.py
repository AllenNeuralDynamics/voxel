"""`vxl check`: check voxel.yaml and, on a station, every instrument."""

from pathlib import Path
from typing import Any

import typer
from vxlib.issues import Level

from vxl.settings import VoxelSettings

from . import files
from .files import HOST
from .instrument import check_instrument, instrument_folder, instrument_names
from .kit import display
from .kit.ask import Json
from .kit.style import GRAY, Command, grid, toolkit

app = typer.Typer()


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
    settings, found = files.parse(files.need_file())
    if settings is not None:
        found = list(settings.problems())  # warnings: what the station leaves out
    with toolkit(json=json) as ui:
        targets: list[tuple[Path, bool, list[Any]]] = [(VoxelSettings.path(), settings is not None, found)]
        if settings is not None and settings.station:
            with ui.progress("Checking instruments…", transient=True):
                targets += [
                    (instrument_folder(name), *check_instrument(instrument_folder(name))) for name in instrument_names()
                ]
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
        display.problems(ui, path, found)
        return
    if found:
        display.problems(ui, path, found, warnings=True)
    else:
        ui.print(f"{display.called(path)} is fine", mark="done")
    rows = grid(GRAY, "")
    rows.add_row("Runs", files.runs(settings))
    if settings.station:
        rows.add_row("Station", settings.station.name)
    if settings.lab:
        rows.add_row("Lab", settings.lab.name or f"{HOST} lab")
    display.indented(ui, rows)
    if settings.station and not instruments:
        ui.print("No instruments yet.", mark="info", detail="Run vxl instrument add to add one")
    for folder, ok, problems in instruments:
        if problems:
            display.problems(ui, folder.stem, problems, warnings=ok)
        else:
            ui.print(f"{folder.stem} is valid", mark="done")
