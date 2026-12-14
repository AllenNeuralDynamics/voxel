"""kit.App: a program built on the kit gets its help pages, -h, --version and a header with its title, and ends errors
and Ctrl+C the way vxl does."""

import sys
from importlib.metadata import version

import pytest

from vxlib import kit

VERSION = version("vxlib")


def ran(
    app: kit.App, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, str]:
    """Run ``app`` as its program with ``args``: its exit code, and what it printed."""
    monkeypatch.setattr(sys, "argv", [app.prog, *args])
    monkeypatch.setattr(kit, "LOGO", ())  # whether the blocks show depends on the console's encoding
    monkeypatch.setattr(kit.MARK, "title", None)
    monkeypatch.setattr(kit.MARK, "version", "")  # App.run sets both
    with pytest.raises(SystemExit) as stop:
        app.run()
    out, err = capsys.readouterr()
    assert isinstance(stop.value.code, int)
    return stop.value.code, out + err


def calibrate_x() -> kit.App:
    """A program of 1 command, as a driver's tool is."""
    app = kit.App("calibrate-x", package="vxlib", title="Calibrate X")

    @app.command()
    def calibrate(fail: bool = False, interrupt: bool = False, _version: kit.Version = False) -> None:
        """Measure X."""
        with kit.toolkit(logo=True) as ui:
            if fail:
                raise kit.CommandError("No laser 'l9' in bench.yaml", "Run calibrate-x bench.yaml to choose one")
            if interrupt:
                raise KeyboardInterrupt
            ui.print("Measured.", mark="done")

    return app


def test_a_program_names_itself_and_its_title_first(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, printed = ran(calibrate_x(), monkeypatch, capsys)

    assert code == 0
    assert printed.split()[:4] == ["Voxel", "Calibrate", "X", VERSION]
    assert printed.rstrip().endswith("Measured.")


def test_a_program_of_1_command_shows_the_mark_on_its_help(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, printed = ran(calibrate_x(), monkeypatch, capsys, "-h")

    assert code == 0
    assert printed.lstrip().startswith(f"Voxel {VERSION}")
    assert "Usage: calibrate-x [OPTIONS]" in printed
    assert "--version" in printed


def test_version_names_the_program(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    code, printed = ran(calibrate_x(), monkeypatch, capsys, "--version")

    assert (code, printed.strip()) == (0, f"calibrate-x {VERSION}")


def test_a_command_error_ends_with_its_hint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, printed = ran(calibrate_x(), monkeypatch, capsys, "--fail")

    assert code == 2
    assert "No laser 'l9' in bench.yaml" in printed
    assert "Run calibrate-x bench.yaml to choose one" in printed


def test_a_usage_error_points_to_the_help(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    code, printed = ran(calibrate_x(), monkeypatch, capsys, "--nope")

    assert code == 2
    assert "Run calibrate-x -h to see help" in printed


def test_ctrl_c_cancels(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    code, printed = ran(calibrate_x(), monkeypatch, capsys, "--interrupt")

    assert code == 130
    assert printed.strip().endswith("Cancelled.")


def test_a_program_of_commands_titles_the_header_with_the_command_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app = kit.App("tool", package="vxlib")

    @app.command()
    def first() -> None:
        with kit.toolkit(logo=True):
            pass

    @app.command()
    def second() -> None:
        pass

    code, printed = ran(app, monkeypatch, capsys, "first")

    assert (code, printed.split()) == (0, ["Voxel", "First", VERSION])
