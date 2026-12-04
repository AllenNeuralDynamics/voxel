from collections.abc import Callable

import pytest

from vxl.devices.axes.simulated import SimulatedDiscreteAxis
from vxl.devices.camera.simulated.simulated import SimulatedCamera
from vxl.devices.temperature_sensor.simulated import SimulatedTemperatureSensor
from vxl.parts import Filter


@pytest.mark.parametrize(
    "create_device",
    [
        pytest.param(lambda: SimulatedCamera("camera", start_delay_s=-1.0), id="negative camera start delay"),
        pytest.param(
            lambda: SimulatedDiscreteAxis("selector", slots={0: "left", 1: "right"}, settle_seconds=float("nan")),
            id="nan settle time",
        ),
    ],
)
def test_simulated_device_rejects_invalid_delays(create_device: Callable[[], object]) -> None:
    with pytest.raises(ValueError, match="finite and non-negative"):
        create_device()


def test_a_slot_that_holds_a_part_takes_its_name() -> None:
    glass = Filter.model_validate({"id": "BP525", "band": ["500 nm", "550 nm"]})

    wheel = SimulatedDiscreteAxis(device_id="fw", slots={0: glass, 1: "empty"}, settle_seconds=0)

    assert wheel.labels == {0: "BP525", 1: "empty"}
    wheel.move_to("BP525", wait=True)
    assert (wheel.state.position, wheel.state.slot) == ("BP525", 0)


def test_simulated_temperature_sensor() -> None:
    sensor = SimulatedTemperatureSensor("sim")
    assert sensor.kind == "temperature_sensor"
    assert sensor.temperature == 22.0
    sensor.simulated_temperature = 37.5
    assert sensor.temperature == 37.5
    sensor.simulated_temperature = -300  # rigup's number setter clamps to the minimum
    assert sensor.temperature == -273.15
    with pytest.raises(ValueError, match="finite"):
        sensor.simulated_temperature = float("nan")
    with pytest.raises(ValueError, match="absolute zero"):
        SimulatedTemperatureSensor("cold", temperature=-300)
    sensor.dispose()
    with pytest.raises(RuntimeError, match="closed"):
        _ = sensor.temperature
