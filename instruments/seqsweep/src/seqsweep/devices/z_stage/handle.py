"""Typed Z-stage handle backed by the shared device-property cache."""

import asyncio

from pydantic import TypeAdapter
from rigup.device import DeviceHandle
from rigup.device.handle import Adapter, PropView

from .base import ZLimits, ZStage

_FLOAT_ADAPTER = TypeAdapter(float)
_POLL_INTERVAL_S = 0.05


class ZStageHandle(DeviceHandle[ZStage]):
    """Typed view of a Z stage: limits, position, moves, and the wait for a move to end and settle."""

    def __init__(self, adapter: Adapter[ZStage]) -> None:
        super().__init__(adapter)
        self.limits_um: PropView[ZLimits] = self.props.view("limits_um", ZLimits.model_validate)
        self.position_um: PropView[float] = self.props.view("position_um", _FLOAT_ADAPTER.validate_python)
        self.is_moving: PropView[bool] = self.props.view("is_moving", TypeAdapter(bool).validate_python)
        self.velocity_mm_s: PropView[float] = self.props.view("velocity_mm_s", _FLOAT_ADAPTER.validate_python)
        self.settle_s: PropView[float] = self.props.view("settle_s", _FLOAT_ADAPTER.validate_python)
        self.motion_timeout_s: PropView[float] = self.props.view("motion_timeout_s", _FLOAT_ADAPTER.validate_python)

    async def set_velocity(self, velocity_mm_s: float) -> None:
        """Set the speed of the following moves, in mm/s; it stays until changed."""
        await self.call("set_velocity", velocity_mm_s)

    async def move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        """Start a move to an absolute Z in um; ``velocity_mm_s`` None: the current speed; a given one replaces it."""
        await self.call("move_abs", z_um, velocity_mm_s)

    async def park(self) -> None:
        """Start the move to the park position."""
        await self.call("park")

    async def await_movement(self, timeout_s: float | None = None) -> None:
        """Wait, without blocking the loop, until the move has ended, then for the stage's settle time.

        ``timeout_s`` None: use the stage's ``motion_timeout_s``. Raises ``TimeoutError`` if the move does not end.
        """
        timeout_s = await self.motion_timeout_s.get() if timeout_s is None else timeout_s
        try:
            async with asyncio.timeout(timeout_s):  # also bounds a status read that never answers
                while await self.is_moving.get():  # noqa: ASYNC110 - the stage offers only is_moving to poll
                    await asyncio.sleep(_POLL_INTERVAL_S)
        except TimeoutError as error:
            raise TimeoutError(f"Z move did not end within {timeout_s:g} s") from error
        await asyncio.sleep(await self.settle_s.get())

    async def abort(self) -> None:
        """Stop the stage where it is. Safe when idle."""
        await self.call("abort")
