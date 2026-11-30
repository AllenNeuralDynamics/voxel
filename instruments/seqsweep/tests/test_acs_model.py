"""The parameter models must name and type the global variables the ACSPL+ programs declare."""

import re
from pathlib import Path

import pytest
from pydantic import BaseModel
from seqsweep.devices.scan_controller import acs_model

PROGRAMS = Path(acs_model.__file__).parent
DECLARATION = re.compile(r"^\s*global\s+(real|int)\s+([^!\n]+)", re.IGNORECASE | re.MULTILINE)
ACSPL_TYPES = {float: "real", int: "int"}
RESULT_VARIABLES = {"pulse_count"}  # declared by the scan pass, read back by the host, never written


def _declared(program: str) -> dict[str, str]:
    """Variable name -> ``real`` / ``int`` for every ``global`` declaration of an .acsp file."""
    text = (PROGRAMS / program).read_text(encoding="utf-8")
    return {
        name.strip(): kind.lower()
        for kind, names in DECLARATION.findall(text)
        for name in names.split(",")
        if name.strip()
    }


def _fields(*models: type[BaseModel]) -> dict[str, str]:
    return {name: ACSPL_TYPES[field.annotation] for model in models for name, field in model.model_fields.items()}


@pytest.mark.parametrize(
    ("program", "models", "not_written"),
    [
        ("home.acsp", (acs_model.HomeParameters,), set()),
        ("scan_pass.acsp", (acs_model.ScanParameters, acs_model.StripParameters), RESULT_VARIABLES),
    ],
)
def test_parameter_models_match_the_acsp_declarations(program, models, not_written):
    declared = _declared(program)
    assert _fields(*models) == {name: kind for name, kind in declared.items() if name not in not_written}


def test_a_float_field_converts_an_int_so_the_real_variable_gets_a_real():
    parameters = acs_model.HomeParameters(home_x_mm=0, home_y_mm=0, move_velocity_mm_s=50, home_axis_x=0, home_axis_y=1)
    assert isinstance(parameters.move_velocity_mm_s, float)
    assert isinstance(parameters.home_axis_y, int)
