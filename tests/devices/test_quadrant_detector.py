import pytest
from rigup.config import DeviceConfig
from rigup.node import LocalNode

from vxl.devices.base import DeviceType
from vxl.devices.quadrant_detector import QuadrantDetector
from vxl.devices.quadrant_detector.simulated import SimulatedQuadrantDetector


def test_simulated_reads_the_beam_it_is_given() -> None:
    qd = SimulatedQuadrantDetector("qd")

    assert isinstance(qd, QuadrantDetector)
    assert qd.kind == DeviceType.QUADRANT_DETECTOR
    assert (qd.x_diff, qd.y_diff, qd.sum) == (0.0, 0.0, 5.0)
    qd.beam_x_diff = 0.5
    qd.beam_y_diff = -0.25
    qd.beam_sum = 2.0
    assert (qd.x_diff, qd.y_diff, qd.sum) == (0.5, -0.25, 2.0)


def test_simulated_clamps_a_negative_sum_to_zero() -> None:
    qd = SimulatedQuadrantDetector("qd")

    qd.beam_sum = -1.0

    assert qd.sum == 0.0


@pytest.mark.parametrize("name", ["beam_x_diff", "beam_y_diff", "beam_sum"])
def test_simulated_rejects_a_nonfinite_beam(name: str) -> None:
    qd = SimulatedQuadrantDetector("qd")

    with pytest.raises(ValueError, match="finite"):
        setattr(qd, name, float("nan"))


def test_a_disposed_simulation_refuses_reads_and_writes() -> None:
    qd = SimulatedQuadrantDetector("qd")
    qd.dispose()
    qd.dispose()

    with pytest.raises(RuntimeError, match="quadrant detector is closed"):
        _ = qd.sum
    with pytest.raises(RuntimeError, match="quadrant detector is closed"):
        qd.beam_sum = 1.0


async def test_a_rig_node_builds_and_streams_the_simulation() -> None:
    node = LocalNode(node_id="test")
    config = DeviceConfig(target="vxl.devices.quadrant_detector.simulated.SimulatedQuadrantDetector")

    handles, errors = await node.build_devices({"qd": config})
    try:
        assert errors == {}
        qd = handles["qd"]
        interface = await qd.interface()
        assert interface.kind == DeviceType.QUADRANT_DETECTOR
        assert all(interface.props[name].units == "V" for name in ("x_diff", "y_diff", "sum"))
        assert await qd.props.get_value("sum") == 5.0
    finally:
        await node.close()
