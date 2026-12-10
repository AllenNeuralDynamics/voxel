"""The root command: its help, its version, the hint for an old command name, and the style of every command."""

from pathlib import Path

import pytest
import rich_toolkit.utils.colors

from vxl.cli.kit.style import Style

from .support import vxl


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
