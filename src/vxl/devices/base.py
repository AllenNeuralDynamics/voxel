from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator
from vxlib.schema import FrozenModel, check_identifier, identifier


class DeviceType(StrEnum):
    DAQ = "daq"
    AREA_CAMERA = "area_camera"
    LINE_CAMERA = "line_camera"
    POWER_METER = "power_meter"
    TEMPERATURE_SENSOR = "temperature_sensor"
    CONTINUOUS_AXIS = "continuous_axis"
    LINEAR_AXIS = "linear_axis"
    ROTATION_AXIS = "rotation_axis"
    DISCRETE_AXIS = "discrete_axis"
    SIGNAL_GENERATOR = "signal_generator"
    GENERATOR = "generator"
    DAQ_AO = "daq_ao"
    DAQ_DO = "daq_do"


def _check_pin_name(value: str) -> str:
    try:
        for part in value.split("/"):
            check_identifier(part, "Pin")
    except ValueError:
        msg = f"pin '{value}' needs 1 or more parts of letters, digits, '_' and '-', joined by '/'"
        raise ValueError(msg) from None
    return value


PinName = Annotated[str, AfterValidator(_check_pin_name)]
"""Hardware terminal name, including slash-separated paths such as ``port0/line1``."""

DeviceId = Annotated[str, identifier("Device ID")]


class Pin(FrozenModel):
    """A physical terminal in the rig wiring. Its direction is relative to the device that declares it."""

    name: PinName
    direction: Literal["in", "out", "in_out"]
    kind: Literal["digital", "analog"]

    @property
    def sends(self) -> bool:
        return self.direction != "in"

    @property
    def receives(self) -> bool:
        return self.direction != "out"
