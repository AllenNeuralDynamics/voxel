import io
from importlib import import_module

import pytest

main_module = import_module("vxl.cli.main")


def test_a_bare_vxl_prints_the_products() -> None:
    output = io.StringIO()

    status = main_module.run([], stdout=output)

    assert status == 0
    assert "station" in output.getvalue()


def test_missing_optional_web_extra_has_an_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_dependency(_module: str) -> None:
        raise ModuleNotFoundError("No module named 'fastapi'", name="fastapi")

    monkeypatch.setattr(main_module, "import_module", missing_dependency)
    errors = io.StringIO()

    status = main_module.run(["station", "start"], stderr=errors)

    assert status == 2
    assert "fastapi" in errors.getvalue()
    assert "vxl[web]" in errors.getvalue()
