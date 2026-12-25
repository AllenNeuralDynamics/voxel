"""The root command: its help, its version, the hint for an old command name, and the style of every command."""

from importlib.metadata import version
from pathlib import Path

import pytest
import rich_toolkit.utils.colors
from rich_toolkit import RichToolkit
from vxlib.cli import Style, toolkit

from vxlib import cli

from .support import vxl

VERSION = version("vxl-app")


@pytest.fixture
def program(monkeypatch: pytest.MonkeyPatch) -> None:
    """The command the person ran. No logo blocks: whether they show depends on the console's encoding."""
    monkeypatch.setattr(cli, "LOGO", ())
    monkeypatch.setattr(cli.MARK, "title", "Devices")
    monkeypatch.setattr(cli.MARK, "version", VERSION)


def header(ui: RichToolkit) -> str:
    """What the toolkit prints when a command opens it."""
    with ui.console.capture() as captured, ui:
        pass
    return captured.get().strip()


def test_a_bare_vxl_lists_its_commands_in_order_of_use(tmp_path: Path) -> None:
    result = vxl(tmp_path)

    assert result.returncode == 0
    commands = result.stdout.partition("Commands:")[2]
    places = [commands.find(f"\n  {name} ") for name in ("setup", "check", "start", "instrument", "devices")]
    assert -1 not in places
    assert places == sorted(places)


def test_version_prints_the_installed_version(tmp_path: Path) -> None:
    result = vxl(tmp_path, "--version")

    assert result.returncode == 0
    assert (result.stdout + result.stderr).startswith("vxl ")


def test_an_unknown_command_points_to_the_help(tmp_path: Path) -> None:
    result = vxl(tmp_path, "init")

    assert result.returncode == 2
    assert "No such command 'init'" in result.stderr
    assert "Run vxl -h to see help" in result.stderr


def test_the_style_does_not_ask_the_terminal_for_its_colors(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(rich_toolkit.utils.colors, "_get_terminal_color", lambda kind, _default: asked.append(kind))

    style = Style()

    assert asked == []
    assert (style.background_color, style.text_color) == ("#000000", "#FFFFFF")


@pytest.mark.usefixtures("program")
def test_a_command_that_asks_starts_with_the_program_and_the_command_name() -> None:
    assert header(toolkit(logo=True)) == f"Voxel Devices {VERSION}"


@pytest.mark.usefixtures("program")
def test_a_title_replaces_the_command_name() -> None:
    assert header(toolkit(logo=True, title="Calibrate")) == f"Voxel Calibrate {VERSION}"


@pytest.mark.usefixtures("program")
def test_no_header_without_the_logo_or_in_json() -> None:
    assert header(toolkit()) == ""
    assert header(toolkit(logo=True, json=True)) == ""
