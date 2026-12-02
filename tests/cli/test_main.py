"""The ``vxl`` command: its help, its version, station init, and a missing web extra."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from vxl.cli import station
from vxl.cli.main import app


def test_a_bare_vxl_prints_its_commands() -> None:
    result = CliRunner().invoke(app, [])

    assert result.exit_code == 2
    for command in ("station", "instrument", "node", "devices"):
        assert command in result.stdout


def test_version_prints_the_installed_version() -> None:
    result = CliRunner().invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.startswith("vxl ")


def test_missing_optional_web_extra_has_an_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_dependency(_module: str) -> None:
        raise ModuleNotFoundError("No module named 'fastapi'", name="fastapi")

    monkeypatch.setattr(station, "import_module", missing_dependency)

    result = CliRunner().invoke(app, ["station", "start"])

    assert result.exit_code == 2
    assert "fastapi" in result.stderr
    assert "vxl[web]" in result.stderr


def test_a_mistyped_subcommand_gets_a_suggestion() -> None:
    result = CliRunner().invoke(app, ["instrument", "lst"])

    assert result.exit_code == 2
    assert "Did you mean 'list'?" in result.stderr


def test_station_init_writes_station_yaml_with_the_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))

    result = CliRunner().invoke(app, ["station", "init", "My station"])

    assert result.exit_code == 0
    assert "name: My station" in (tmp_path / "station.yaml").read_text()
