"""``vxl instrument`` and ``vxl station check``: the station's instruments, by name."""

import json
from importlib import resources
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from vxl.cli.main import app


def _vxl(*args: str) -> Result:
    return CliRunner().invoke(app, list(args))


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Voxel home of the test's own, with no station.yaml and no instruments."""
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    return tmp_path


def _folder(home: Path, name: str, rig: str) -> Path:
    folder = home / "instruments" / f"{name}.voxel"
    folder.mkdir(parents=True)
    (folder / "rig.yaml").write_text(rig, encoding="utf-8")
    return folder


def test_the_shipped_templates_are_named_by_package() -> None:
    result = _vxl("instrument", "templates")

    assert result.exit_code == 0
    assert any(line.split()[0] == "vxl_spim/z-step" for line in result.stdout.splitlines())


def test_create_makes_an_instrument_that_list_shows_and_passes_its_checks(home: Path) -> None:
    assert _vxl("instrument", "create", "demo", "--template", "vxl_spim/z-step").exit_code == 0
    assert (home / "instruments" / "demo.voxel" / "rig.yaml").is_file()

    assert _vxl("instrument", "list").stdout.split() == ["demo", "valid"]
    assert _vxl("instrument", "check", "demo").exit_code == 0


@pytest.mark.parametrize(
    ("name", "template", "message"),
    [
        ("bad name", "vxl_spim/z-step", "may use only"),
        ("other", "vxl_spim/nope", "No template 'vxl_spim/nope'"),
        ("other", "spim/z-step", "No template 'spim/z-step'"),
    ],
    ids=["name", "template", "old-alias"],
)
@pytest.mark.usefixtures("home")
def test_create_refuses_a_bad_name_or_template(name: str, template: str, message: str) -> None:
    result = _vxl("instrument", "create", name, "--template", template)

    assert result.exit_code == 2
    assert message in result.stderr


@pytest.mark.usefixtures("home")
def test_create_refuses_a_name_that_exists() -> None:
    _vxl("instrument", "create", "demo", "--template", "vxl_spim/z-step")

    result = _vxl("instrument", "create", "demo", "--template", "vxl_spim/z-step")

    assert result.exit_code == 2
    assert "already exists" in result.stderr


@pytest.mark.usefixtures("home")
def test_create_takes_a_template_file(tmp_path: Path) -> None:
    template = tmp_path / "mine.yaml"
    template.write_bytes((resources.files("vxl_spim") / "templates" / "z-step.yaml").read_bytes())

    assert _vxl("instrument", "create", "mine", "--template", str(template)).exit_code == 0


def test_create_reads_the_package_named_in_the_template(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = home / "lab_scopes"
    templates = package / "templates"
    templates.mkdir(parents=True)
    (package / "__init__.py").touch()
    (templates / "sheet.yaml").write_bytes((resources.files("vxl_spim") / "templates" / "z-step.yaml").read_bytes())
    monkeypatch.syspath_prepend(home)

    result = _vxl("instrument", "create", "demo", "--template", "lab_scopes/sheet")

    assert result.exit_code == 0
    assert _vxl("instrument", "check", "demo").exit_code == 0


def test_check_reports_an_unreadable_rig_with_its_code(home: Path) -> None:
    _folder(home, "scope", "target: no.such.Instrument\n")
    result = _vxl("instrument", "check", "scope", "--json")

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["targets"][0]["violations"][0]["code"].startswith("rig.")


@pytest.mark.usefixtures("home")
def test_check_exits_2_for_a_name_with_no_folder() -> None:
    result = _vxl("instrument", "check", "ghost")

    assert result.exit_code == 2
    assert "target.not_found" in result.stdout


@pytest.mark.usefixtures("home")
def test_station_check_without_a_station_yaml_is_invalid() -> None:
    result = _vxl("station", "check")

    assert result.exit_code == 1
    assert "station.load" in result.stdout
