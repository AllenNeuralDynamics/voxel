"""Typed Z-stage handle backed by the shared device-property cache."""

import asyncio

from pydantic import TypeAdapter
from rigup.device import DeviceHandle
from rigup.device.handle import Adapter, PropView

from .base import ZLimits, ZStage

_FLOAT_ADAPTER = TypeAdapter(float)
_POLL_INTERVAL_S = 0.05  # waiting for a normal move to end
_REFERENCE_POLL_INTERVAL_S = 0.5  # a reference move takes seconds: no need to ask twenty times a second


class ZStageHandle(DeviceHandle[ZStage]):
    """Typed view of a Z stage: limits, position, moves, and the wait for a move to end and settle."""

    def __init__(self, adapter: Adapter[ZStage]) -> None:
        super().__init__(adapter)
        self.limits_um: PropView[ZLimits] = self.props.view("limits_um", ZLimits.model_validate)
        self.position_um: PropView[float] = self.props.view("position_um", _FLOAT_ADAPTER.validate_python)
        self.settle_s: PropView[float] = self.props.view("settle_s", _FLOAT_ADAPTER.validate_python)
        self.motion_timeout_s: PropView[float] = self.props.view("motion_timeout_s", _FLOAT_ADAPTER.validate_python)

    async def start_reference_move(self) -> None:
        """Start the reference move: the stage moves to its reference mark. Only ``SeqSweep.open()`` calls this."""
        await self.call("start_reference_move")

    async def await_referenced(self, timeout_s: float | None = None) -> None:
        """Wait until the reference move has ended. ``timeout_s`` None: the stage's ``motion_timeout_s``.

        Raises ``TimeoutError`` if the stage is still not referenced by then.
        """
        timeout_s = await self.motion_timeout_s.get() if timeout_s is None else timeout_s
        try:
            async with asyncio.timeout(timeout_s):
                while not await self.read_is_referenced():  # noqa: ASYNC110 - the stage offers only a read to poll
                    await asyncio.sleep(_REFERENCE_POLL_INTERVAL_S)
        except TimeoutError as error:
            raise TimeoutError(f"Z is still not referenced after {timeout_s:g} s") from error

    async def read_is_referenced(self) -> bool:
        """Whether the stage is referenced, read from the stage now."""
        return TypeAdapter(bool).validate_python(await self.call("read_is_referenced"))

    async def read_is_moving(self) -> bool:
        """Whether the stage is still travelling to its target, read from the stage now."""
        return TypeAdapter(bool).validate_python(await self.call("read_is_moving"))

    async def read_velocity(self) -> float:
        """The stage's current speed in mm/s, read from the stage now."""
        return _FLOAT_ADAPTER.validate_python(await self.call("read_velocity"))

    async def set_velocity(self, velocity_mm_s: float) -> float:
        """Set the speed of the following moves, in mm/s; it stays until changed. Returns the speed the stage took."""
        return _FLOAT_ADAPTER.validate_python(await self.call("set_velocity", velocity_mm_s))

    async def move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        """Start a move to an absolute Z in um; ``velocity_mm_s`` None: the current speed; a given one replaces it."""
        await self.call("move_abs", z_um, velocity_mm_s)

    async def move_rel(self, dz_um: float, velocity_mm_s: float | None = None) -> None:
        """Start a move by a relative step in um (+ is away from the sample); allowed while unreferenced."""
        await self.call("move_rel", dz_um, velocity_mm_s)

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
                while await self.read_is_moving():  # noqa: ASYNC110 - the stage offers only a read to poll
                    await asyncio.sleep(_POLL_INTERVAL_S)
        except TimeoutError as error:
            raise TimeoutError(f"Z move did not end within {timeout_s:g} s") from error
        await asyncio.sleep(await self.settle_s.get())

    async def abort(self) -> None:
        """Stop the stage where it is. Safe when idle."""
        await self.call("abort")
