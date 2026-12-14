from collections.abc import Callable

import pytest
from vxl_core.devices.axes.simulated import SimulatedDiscreteAxis
from vxl_core.devices.camera.simulated.simulated import SimulatedCamera
from vxl_core.parts import Filter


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
