"""Open-loop positioning for a Newport Agilis AG-LS25 or AG-LS25-27 linear stage."""

import asyncio
import math
from dataclasses import dataclass

from rigup.interface import action, fact, stream
from vxl_core.devices.axes.continuous.base import AxisResolution, ScanAbility, ScanState, Sweep
from vxl_core.devices.axes.continuous.linear import LinearAxis
from vxl_core.devices.base import Pin
from vxl_drivers.axes.agilis._hub import READY, AgilisHub
from vxlib.vector import Span

TRAVEL_UM = {"AG-LS25": 12_000.0, "AG-LS25-27": 27_000.0}
STEP_RATE_HZ = 666.0  # PR at the configured amplitude with zero step delay
SEEK_JOG = 3  # Fast seek at maximum amplitude.
CALIBRATION_JOG = 4  # Count steps at the same amplitude as a PR move.
_POLL_S = 0.02
_SETTLE_S = 0.01


@dataclass(frozen=True)
class StepSize:
    """Average travel per step in each direction, in µm."""

    forward: float
    backward: float


@dataclass(frozen=True)
class _Anchor:
    """Estimated position and step count at the start of a move."""

    um: float
    steps: int


class AgilisHomingError(RuntimeError):
    """Homing or measuring the step size failed."""


class AgilisLinearAxis(LinearAxis):
    """An Agilis stage whose position is estimated from its step count since homing.

    The step sizes and amplitude are fixed for the session. Without configured step sizes the axis can home
    and measure them. The measured values can then be used to open a positioning session.
    """

    def __init__(
        self,
        device_id: str,
        *,
        hub: AgilisHub,
        channel: int = 1,
        axis: int = 1,
        model: str = "AG-LS25",
        step_size_um: tuple[float, float] | None = None,
        step_amplitude: int = 16,
        backoff_steps: int = 100,
    ) -> None:
        super().__init__(device_id=device_id)
        if model not in TRAVEL_UM:
            raise ValueError(f"Agilis model must be one of {sorted(TRAVEL_UM)}, got {model!r}")
        if not 1 <= step_amplitude <= 50:
            raise ValueError("step_amplitude must be in 1..50")
        if backoff_steps < 1:
            raise ValueError("backoff_steps must be positive")
        self.hub = hub
        self.channel = channel
        self.axis = axis
        self._model = model
        self._travel_um = TRAVEL_UM[model]
        self._backoff_steps = backoff_steps
        self._amplitude = step_amplitude
        self._step = StepSize(*step_size_um) if step_size_um is not None else None
        self._limits = self._usable_travel(self._step) if self._step else Span(0.0, 0.0)
        self._anchor: _Anchor | None = None
        self._task: asyncio.Task[None] | None = None
        self._failure: str | None = None
        self._measured: tuple[float, float] | None = None
        self._disposed = False

        hub.reserve_axis(channel, axis)
        try:
            # Both directions and the pulse delay may have been set by a previous client.
            hub.command(channel, axis, "SU", f"+{step_amplitude}")
            hub.command(channel, axis, "SU", f"-{step_amplitude}")
            hub.command(channel, axis, "DL", 0)
            hub.steps(channel, axis)  # Seed the cached count before another channel starts moving.
        except Exception:
            hub.release_axis(channel, axis)
            raise

    def _usable_travel(self, size: StepSize) -> Span:
        if not all(math.isfinite(value) and value > 0 for value in (size.forward, size.backward)):
            raise ValueError("step_size_um must contain two finite, positive distances")
        high = self._travel_um - self._backoff_steps * (size.forward + size.backward)
        if high <= 0:
            raise ValueError("backoff_steps must leave positive travel between the switches")
        return Span(0.0, high)

    def _get_position(self) -> float:
        if self._anchor is None or self._step is None:
            return 0.0
        return self._position_at(self.hub.steps(self.channel, self.axis), self._anchor, self._step)

    @staticmethod
    def _position_at(steps: int, anchor: _Anchor, size: StepSize) -> float:
        moved = steps - anchor.steps
        return anchor.um + moved * (size.forward if moved >= 0 else size.backward)

    @property
    def is_moving(self) -> bool:
        return self._task is not None or (not self._disposed and self.hub.state(self.channel, self.axis) != READY)

    @property
    def scan_state(self) -> ScanState:
        return "idle"

    @property
    def fault(self) -> str | None:
        if self._disposed:
            return "axis is closed"
        if self._failure:
            return self._failure
        if self._task is not None:
            return "homing or calibration in progress"
        if self._anchor is None:
            return "not homed"
        if self._step is None:
            return "configure step_size_um and reopen the axis to move"
        if self.hub.limit_active(self.channel, self.axis):
            return "limit switch closed"
        return None

    @property
    def limits(self) -> Span:
        return self._limits

    @property
    def abilities(self) -> list[ScanAbility]:
        return []

    @property
    def pins(self) -> list[Pin]:
        return []

    @property
    def resolution(self) -> AxisResolution:
        """Average forward step at the configured amplitude."""
        return AxisResolution(move=self._step.forward if self._step else None)

    def _get_speed(self) -> float:
        return STEP_RATE_HZ * self._step.forward if self._step else 0.0

    def _set_speed(self, value: float) -> None:
        if not math.isclose(value, self._get_speed()):
            raise ValueError(f"{self.id} has a fixed step rate")

    def _get_speed_range(self) -> Span:
        speed = self._get_speed()
        return Span(speed, speed)

    def _get_acceleration(self) -> float:
        return self._get_speed() * STEP_RATE_HZ

    def _set_acceleration(self, value: float) -> None:
        if not math.isclose(value, self._get_acceleration()):
            raise ValueError(f"{self.id} has no settable acceleration")

    def _get_acceleration_range(self) -> Span:
        acceleration = self._get_acceleration()
        return Span(acceleration, acceleration)

    def move_to(self, position: float) -> None:
        if reason := self.fault:
            raise RuntimeError(f"{self.id} cannot move: {reason}")
        if not self.limits.low <= position <= self.limits.high:
            raise ValueError(f"{self.id} cannot reach {position} µm (limits {self.limits})")
        if self.is_moving:
            raise RuntimeError(f"{self.id} is moving")
        anchor, size = self._anchor, self._step
        if anchor is None or size is None:
            raise RuntimeError(f"{self.id} needs a calibrated reference")
        steps_now = self.hub.steps(self.channel, self.axis)
        here = self._position_at(steps_now, anchor, size)
        distance = position - here
        scale = size.forward if distance > 0 else size.backward
        steps = round(distance / scale)
        # At either end the nearest whole step can lie outside the usable travel.
        endpoint = here + steps * scale
        tolerance = math.ulp(self._travel_um)
        if endpoint < self._limits.low - tolerance:
            steps += 1
        elif endpoint > self._limits.high + tolerance:
            steps -= 1
        if steps:
            try:
                self.hub.command(self.channel, self.axis, "PR", steps)
            except OSError as error:
                # PR may have started even if its acknowledgement never arrived.
                self._stop_after_failure(f"move failed: {error}")
                raise
            self._anchor = _Anchor(um=here, steps=steps_now)

    def halt(self) -> None:
        if self._disposed:
            return
        if self._task is not None and not self._task.done():
            self._task.cancel()
            self._failure = "homing or calibration stopped"
        try:
            self.hub.stop(self.channel, self.axis)
        except Exception as error:
            self._anchor = None
            self._failure = f"could not confirm stop: {error}"
            raise

    def arm_steps(self, spacing: float, count: int, pin: str) -> float:
        raise NotImplementedError(f"{self.id} cannot step on pulses")

    def sweep(self, sweep: Sweep) -> Sweep:
        raise NotImplementedError(f"{self.id} cannot sweep")

    def run_up(self, speed: float) -> float:
        if self._step is None:
            raise ValueError("configure step_size_um to estimate run-up distance")
        return speed**2 / (2 * self._get_acceleration())

    def step_time(self, spacing: float) -> float:
        if self._step is None:
            raise ValueError("configure step_size_um to estimate positioning time")
        size = self._step.forward if spacing > 0 else self._step.backward
        return abs(spacing) / size / STEP_RATE_HZ + _SETTLE_S

    @action(label="Home", desc="Find zero just above the lower switch")
    def home(self) -> None:
        """Start homing. Poll is_moving for completion and check fault."""
        self._start_reference(measure=False)

    @action(label="Calibrate", desc="Measure forward and backward step sizes across the full travel")
    def calibrate(self) -> None:
        """Start measuring step sizes. Read measured_step_size_um after completion."""
        self._start_reference(measure=True)

    def _start_reference(self, *, measure: bool) -> None:
        if self._disposed:
            raise RuntimeError(f"{self.id} is closed")
        if self.is_moving:
            raise RuntimeError(f"{self.id} is moving")
        loop = asyncio.get_running_loop()
        self._anchor = None
        self._failure = None
        if measure:
            self._measured = None
        self._task = loop.create_task(self._reference(measure))
        self._task.add_done_callback(self._reference_finished)

    def _reference_finished(self, _task: asyncio.Task[None]) -> None:
        self._task = None
        if self._disposed:
            self.hub.release_axis(self.channel, self.axis)

    async def _reference(self, measure: bool) -> None:
        try:
            await self._leave_limit()
            await self._seek_limit(-SEEK_JOG)
            measured = await self._measure_steps() if measure else None
            await self._back_off(self._backoff_steps)
            self.hub.zero(self.channel, self.axis)
            self._anchor = _Anchor(0.0, 0)
            if measured is not None:
                self._measured = (measured.forward, measured.backward)
        except asyncio.CancelledError:
            if self._failure is None:
                self._stop_after_failure("homing or calibration cancelled")
            raise
        except Exception as error:
            self._stop_after_failure(f"{'calibration' if measure else 'homing'} failed: {error}")

    def _stop_after_failure(self, message: str) -> None:
        self._anchor = None
        try:
            self.hub.stop(self.channel, self.axis)
        except Exception as error:
            message = f"{message}; could not confirm stop: {error}"
        self._failure = message
        self.log.error("%s: %s", self.id, message)

    async def _measure_steps(self) -> StepSize:
        ch, ax = self.channel, self.axis
        self.hub.zero(ch, ax)
        await self._back_off(self._backoff_steps)
        await self._seek_limit(CALIBRATION_JOG)
        forward = self.hub.steps(ch, ax)
        self.hub.zero(ch, ax)
        await self._back_off(-self._backoff_steps)
        await self._seek_limit(-CALIBRATION_JOG)
        backward = -self.hub.steps(ch, ax)
        if min(forward, backward) <= self._backoff_steps:
            raise AgilisHomingError(f"counted {forward} steps forward and {backward} back across the travel")
        size = StepSize(self._travel_um / forward, self._travel_um / backward)
        self._usable_travel(size)
        return size

    async def _leave_limit(self) -> None:
        # PH cannot distinguish the lower and upper switches. MV cannot start on either one.
        for steps in (self._backoff_steps, -2 * self._backoff_steps):
            if not self.hub.limit_active(self.channel, self.axis):
                return
            await self._run("PR", steps)
        if self.hub.limit_active(self.channel, self.axis):
            raise AgilisHomingError("the limit switch stays closed")

    async def _back_off(self, steps: int) -> None:
        await self._run("PR", steps)
        if self.hub.limit_active(self.channel, self.axis):
            raise AgilisHomingError("the limit switch stays closed after backoff")

    async def _seek_limit(self, jog: int) -> None:
        await self._run("MV", jog)
        if not self.hub.limit_active(self.channel, self.axis):
            raise AgilisHomingError(f"MV{jog} ended with the limit switch open")

    async def _run(self, verb: str, value: int) -> None:
        self.hub.command(self.channel, self.axis, verb, value)
        while True:
            await asyncio.sleep(_POLL_S)
            if self.hub.state(self.channel, self.axis) == READY:
                return

    @property
    @fact(label="Model")
    def model(self) -> str:
        return self._model

    @property
    @stream("slow", label="Homed")
    def homed(self) -> bool:
        return self._anchor is not None

    @property
    @fact(label="Step size", desc="Configured forward and backward µm per step")
    def step_size_um(self) -> tuple[float, float] | None:
        return (self._step.forward, self._step.backward) if self._step else None

    @property
    @stream("slow", label="Measured step size", desc="Forward and backward µm per step from the latest calibration")
    def measured_step_size_um(self) -> tuple[float, float] | None:
        return self._measured

    @property
    @stream(label="Step count", desc="Controller steps since the last zero")
    def step_count(self) -> int:
        if self._disposed:
            raise RuntimeError(f"{self.id} is closed")
        return self.hub.steps(self.channel, self.axis)

    @property
    @fact(label="Step amplitude", desc="Fixed amplitude in both directions (1-50)")
    def step_amplitude(self) -> int:
        return self._amplitude

    def dispose(self) -> None:
        if self._disposed:
            return
        try:
            self.halt()
        finally:
            self._disposed = True
            self._anchor = None
            if self._task is None:
                self.hub.release_axis(self.channel, self.axis)


__all__ = ["AgilisHomingError", "AgilisLinearAxis", "StepSize"]
