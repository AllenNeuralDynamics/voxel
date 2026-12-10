"""voxel.yaml from the terminal: what it runs, reading it with its problems shown, and making it from setup's
answers."""

import socket
from enum import StrEnum
from pathlib import Path
from typing import Any

import typer
from pydantic import ValidationError
from rich_toolkit import RichToolkit
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from vxl.errors import NotSetUpError
from vxl.settings import VoxelSettings

from .kit import display
from .kit.ask import CommandError
from .kit.style import toolkit

HOST = socket.gethostname().split(".")[0]


class Part(StrEnum):
    """What a computer runs: the answers to setup's first question, and the voxel.yaml sections."""

    STATION = "station"
    NODES = "nodes"


def part_of(settings: VoxelSettings) -> Part | None:
    """What the file runs: nodes, a station, or None for nothing."""
    return Part.NODES if settings.nodes else Part.STATION if settings.station else None


def runs(settings: VoxelSettings) -> str:
    """What the file runs, in words."""
    if settings.nodes:
        return "Nodes"
    if settings.station:
        return "A station and a lab" if settings.lab else "A station"
    return "Nothing"


def parse(text: str) -> tuple[VoxelSettings | None, list[display.Issue]]:
    """The settings in a voxel.yaml text, or None and its problems."""
    try:
        return VoxelSettings.from_text(text), []
    except YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        return None, [
            display.Issue([f"line {mark.line + 1}"] if mark else [], getattr(error, "problem", None) or str(error))
        ]
    except ValidationError as error:
        return None, [display.Issue(list(e["loc"]), e["msg"], e["type"]) for e in error.errors()]


def read_text(ui: RichToolkit, text: str, name: Path | str) -> VoxelSettings | None:
    """The settings in a voxel.yaml text; None after it shows the problems."""
    settings, found = parse(text)
    if settings is None:
        display.problems(ui, name, found)
    return settings


def need_file() -> str:
    """voxel.yaml's text, or the command stops."""
    try:
        return VoxelSettings.text()
    except NotSetUpError as error:
        raise CommandError(f"No voxel.yaml in {display.called(error.home)}", error.HINT) from None


def read_file() -> VoxelSettings:
    """voxel.yaml, or the command stops: no file, or a file with problems (shown first)."""
    with toolkit() as ui:
        settings = read_text(ui, need_file(), VoxelSettings.path())
    if settings is None:
        raise typer.Exit(1)
    return settings


SECTIONS = ("schema_version", "id", "machine", "lab", "station", "nodes")  # the sections of voxel.yaml, in order


def document(a: dict[str, Any], old: str, made_id: str) -> str:
    """voxel.yaml with the answers. It starts from the file as it is, so comments and other settings stay."""
    doc = YAML().load(old) if old else CommentedMap()
    put(doc, "schema_version", 1)
    put(doc, "id", a["id"] or made_id)
    if "machine_store" in a:
        machine_section = section(doc, "machine")
        machine_section["store"], machine_section["scratch"] = a["machine_store"], a["machine_scratch"]
        put(doc, "machine", machine_section)
    if a["lab"]:
        lab = section(doc, "lab")
        lab["name"] = a["lab_name"]
        put(doc, "lab", lab)
    else:
        doc.pop("lab", None)
    if a.get("station_name"):
        station_section = section(doc, "station")
        station_section["name"] = a["station_name"]
        put(doc, "station", station_section)
    else:
        doc.pop("station", None)
    if a["part"] == Part.NODES:
        put(doc, "nodes", CommentedMap((node, CommentedMap(address=address)) for node, address in a["nodes"].items()))
    else:
        doc.pop("nodes", None)
    return display.dump(doc)


def section(doc: CommentedMap, key: str) -> CommentedMap:
    """A section of the file as it is, or a new one."""
    value = doc.get(key)
    return value if isinstance(value, CommentedMap) else CommentedMap()


def put(doc: CommentedMap, key: str, value: Any) -> None:
    """Sets a section; a new one goes in its place in SECTIONS."""
    if key in doc:
        doc[key] = value
        return
    later = [k for k in doc if k in SECTIONS and SECTIONS.index(k) > SECTIONS.index(key)]
    doc.insert(list(doc).index(later[0]) if later else len(doc), key, value)
