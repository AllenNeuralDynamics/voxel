import asyncio
from unittest.mock import Mock, call

import pytest
from vxl_drivers.axes.agilis import AgilisCommunicationError, AgilisHub, AgilisLinearAxis


@pytest.fixture
def hub() -> Mock:
    hub = Mock(spec=AgilisHub)
    hub.state.return_value = 0
    hub.steps.return_value = 0
    hub.limit_active.return_value = False
    return hub


@pytest.fixture
def calibration_hub(hub: Mock) -> Mock:
    def answer_motion(_channel: int, _axis: int, verb: str, value: int) -> None:
        if verb == "MV":
            hub.limit_active.return_value = True
            hub.steps.return_value = {4: 200_000, -4: -250_000, -3: 0}[value]
        elif verb == "PR":
            hub.limit_active.return_value = False

    hub.command.side_effect = answer_motion
    hub.zero.side_effect = lambda *_: setattr(hub.steps, "return_value", 0)
    return hub


class TestMotion:
    @staticmethod
    async def wait_until_still(axis: AgilisLinearAxis) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2
        while axis.is_moving:
            if loop.time() >= deadline:
                pytest.fail(f"{axis.id} is still moving")
            await asyncio.sleep(0.001)

    async def test_calibration_preserves_geometry_and_position_uses_both_step_sizes(
        self, calibration_hub: Mock
    ) -> None:
        axis = AgilisLinearAxis("x", hub=calibration_hub, step_size_um=(0.12, 0.10))
        facts = (axis.limits, axis.resolution)
        axis.calibrate()
        await self.wait_until_still(axis)
        assert axis.fault is None
        assert axis.measured_step_size_um == pytest.approx((0.06, 0.048))
        assert (axis.limits, axis.resolution) == facts

        axis.move_to(6.0)
        calibration_hub.command.assert_called_with(1, 1, "PR", 50)
        calibration_hub.steps.return_value = 50
        axis.move_to(1.0)
        calibration_hub.command.assert_called_with(1, 1, "PR", -50)
        calibration_hub.steps.return_value = 0
        assert axis.position == pytest.approx(1.0)
        with pytest.raises(ValueError, match="cannot reach"):
            axis.move_to(-1.0)

    async def test_rounding_steps_keeps_both_travel_limits(self, calibration_hub: Mock) -> None:
        axis = AgilisLinearAxis("x", hub=calibration_hub, step_size_um=(0.10, 0.06))
        axis.home()
        await self.wait_until_still(axis)
        axis.move_to(0.10)
        calibration_hub.steps.return_value = 1

        # Two backward steps would end at -0.02 µm.
        axis.move_to(0.0)
        calibration_hub.command.assert_called_with(1, 1, "PR", -1)
        calibration_hub.steps.return_value = 0
        assert axis.position == pytest.approx(0.04)

        # From +0.04 µm, the nearest forward step is 0.04 µm past the upper limit.
        axis.move_to(axis.limits.high)
        calibration_hub.command.assert_called_with(1, 1, "PR", 119_839)
        calibration_hub.steps.return_value = 119_839
        assert axis.position == pytest.approx(axis.limits.high - 0.06)

    async def test_calibration_only_session_requires_reopening_to_enable_positions(self, calibration_hub: Mock) -> None:
        axis = AgilisLinearAxis("x", hub=calibration_hub)
        axis.calibrate()
        await self.wait_until_still(axis)
        assert axis.homed
        assert axis.measured_step_size_um == pytest.approx((0.06, 0.048))
        assert axis.limits == (0.0, 0.0)
        with pytest.raises(RuntimeError, match="step_size_um"):
            axis.move_to(0.0)

    async def test_lost_move_acknowledgement_requires_homing_again(self, calibration_hub: Mock) -> None:
        hub = calibration_hub
        axis = AgilisLinearAxis("x", hub=hub, channel=2, axis=2, step_size_um=(0.06, 0.048))
        axis.home()
        await self.wait_until_still(axis)
        answer_motion = hub.command.side_effect

        def lose_reply(_channel: int, _axis: int, verb: str, steps: int) -> None:
            assert (verb, steps) == ("PR", 50)
            hub.state.return_value = 1
            raise AgilisCommunicationError("missing move acknowledgement")

        hub.command.side_effect = lose_reply
        hub.stop.side_effect = lambda *_: setattr(hub.state, "return_value", 0)
        with pytest.raises(AgilisCommunicationError, match="missing move acknowledgement"):
            axis.move_to(3.0)
        hub.stop.assert_called_once_with(2, 2)
        assert not axis.homed
        assert "missing move acknowledgement" in str(axis.fault)

        hub.command.side_effect = answer_motion
        hub.command.reset_mock()
        with pytest.raises(RuntimeError, match="cannot move"):
            axis.move_to(3.0)
        hub.command.assert_not_called()
        axis.home()
        await self.wait_until_still(axis)
        axis.move_to(3.0)
        hub.command.assert_called_with(2, 2, "PR", 50)

    async def test_failed_status_read_stops_an_accepted_seek(self, hub: Mock) -> None:
        axis = AgilisLinearAxis("x", hub=hub, step_size_um=(0.06, 0.048))

        def lose_status(_channel: int, _axis: int, verb: str, _value: int) -> None:
            if verb == "MV":
                hub.state.side_effect = OSError("missing status reply")

        hub.command.side_effect = lose_status
        hub.stop.side_effect = lambda *_: setattr(hub.state, "side_effect", None)
        axis.home()
        await self.wait_until_still(axis)
        hub.stop.assert_called_with(1, 1)
        assert not axis.homed
        assert "missing status reply" in str(axis.fault)

    async def test_closed_switch_after_backoff_keeps_axis_unhomed(self, hub: Mock) -> None:
        axis = AgilisLinearAxis("x", hub=hub, step_size_um=(0.06, 0.048))
        hub.limit_active.side_effect = [False, True, True]
        axis.home()
        await self.wait_until_still(axis)
        assert not axis.homed
        assert "switch" in str(axis.fault)
        hub.zero.assert_not_called()


def test_second_dispose_leaves_the_replacement_axis_alone(hub: Mock) -> None:
    old = AgilisLinearAxis("old", hub=hub)
    old.dispose()
    replacement = AgilisLinearAxis("new", hub=hub)
    hub.reset_mock()
    old.dispose()
    hub.stop.assert_not_called()
    hub.release_axis.assert_not_called()
    replacement.dispose()
    hub.release_axis.assert_called_once_with(1, 1)


def test_failed_amplitude_setup_releases_reservation_and_retry_sets_both_directions(hub: Mock) -> None:
    def reject_reverse(_channel: int, _axis: int, verb: str, value: str) -> None:
        if verb == "SU" and value == "-25":
            raise OSError("reverse amplitude refused")

    hub.command.side_effect = reject_reverse
    with pytest.raises(OSError, match="reverse amplitude refused"):
        AgilisLinearAxis("x", hub=hub, step_amplitude=25)
    hub.release_axis.assert_called_once_with(1, 1)
    hub.reset_mock(side_effect=True)
    axis = AgilisLinearAxis("x", hub=hub, step_amplitude=20)
    assert axis.step_amplitude == 20
    hub.command.assert_has_calls(
        [call(1, 1, "SU", "+20"), call(1, 1, "SU", "-20"), call(1, 1, "DL", 0)], any_order=True
    )
    axis.dispose()


@pytest.mark.parametrize("sizes", [(float("nan"), 0.05), (100.0, 100.0)])
def test_unusable_travel_is_rejected_before_contacting_controller(hub: Mock, sizes: tuple[float, float]) -> None:
    with pytest.raises(ValueError, match=r"step|backoff|travel"):
        AgilisLinearAxis("x", hub=hub, step_size_um=sizes)
    hub.reserve_axis.assert_not_called()
