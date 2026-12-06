"""1 Newport Agilis linear stage (AG-LS25 or AG-LS25-27) on an AG-UC2 or AG-UC8 controller, as a linear axis in µm.

Agilis piezo motors are open loop: the controller counts steps but cannot tell where the stage is. This driver turns
the step count into µm with the average step size in each direction, which differ, and finds its zero at a limit
switch. Facts from Newport's manual (A824E): the AG-LS25 travels 12 mm and the AG-LS25-27 27 mm between electrical
limit switches; individual steps are not 100 % repeatable; ``MV`` (move to a limit) does not move while a limit
switch is closed, so a ``PR`` first leaves it; the average step size is the travel divided by the steps counted
between the limits (the sequence ``MV-3``, ``ZP``, ``PR100``, ``MV4``, ``TP`` that the manual gives under ``MV``);
``PR`` and ``MV4`` use the step amplitude set with ``SU``, ``MV-3`` the largest one. ``PH`` says that a switch is
closed, not which one. Measured on an AG-UC8
(v2.2.1): ``PR`` steps at about 660 steps/s, as the manual gives for ``JA4``. What only a real stage can confirm is
in the README beside this file.
"""

import threading
import time
from dataclasses import dataclass

from rigup.interface import action, fact, integer, stream
from vxl_drivers.axes.agilis._hub import READY, AgilisHub
from vxlib.vector import Span

from vxl.devices.axes.continuous.base import AxisResolution, ScanAbility, ScanState, Sweep
from vxl.devices.axes.continuous.linear import LinearAxis
from vxl.devices.base import Pin

UM_PER_MM = 1000.0

TRAVEL_MM = {"AG-LS25": 12.0, "AG-LS25-27": 27.0}
"""The travel between the limit switches, from Newport's specifications."""

NOMINAL_UM_PER_STEP = {"AG-LS25": 0.05, "AG-LS25-27": 0.1}
"""Newport's minimum incremental motion: a stand-in for the step size until :meth:`home` measures it."""

STEP_RATE_HZ = 666.0
"""The steps per second of a ``PR`` move at the set amplitude (Newport gives 666 for ``JA4``; measured 660)."""

SEEK_JOG = 3
"""``MV`` speed to find a limit: 1700 steps/s at the largest amplitude."""

CALIBRATION_JOG = 4
"""``MV`` speed to count the steps across the travel: 666 steps/s at the set amplitude, the one ``PR`` uses."""

_POLL_S = 0.02
_SETTLE_S = 0.01


@dataclass(frozen=True)
class StepSize:
    """The average distance of 1 step forward and of 1 step backward, in µm."""

    forward: float
    backward: float


@dataclass(frozen=True)
class _Anchor:
    """A known position and the step count there: the position at another count follows from the step sizes."""

    um: float
    steps: int


class AgilisHomingError(RuntimeError):
    """Homing or measuring the step size failed."""


class AgilisLinearAxis(LinearAxis):
    """An Agilis linear stage on ``channel`` (1-4 on an AG-UC8, 1 on an AG-UC2) and ``axis`` (1 or 2) of a shared
    :class:`AgilisHub`, in µm.

    - After power-on it has a fault until :meth:`home` has run: home drives it to its lower limit switch, backs off
      ``backoff_steps`` and makes that 0. Its upper limit is the travel less twice the back-off, so moves stay clear
      of both switches.
    - ``step_size_um`` (forward, backward) gives the step size; without it, home measures it by counting the steps
      across the whole travel in both directions, which takes a few minutes. Changing ``step_amplitude`` changes the
      step size, so the axis then reports a fault until it is homed again with ``measure`` on.
    - It moves to positions only: the controller has no trigger input or output (``abilities`` is empty). Its speed
      is the controller's fixed step rate times the forward step size; neither speed nor acceleration can be set.
    - ``halt`` stops it with ``ST``, and ends homing.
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
        step_amplitude: int | None = None,
        backoff_steps: int = 100,
    ) -> None:
        super().__init__(device_id=device_id)
        if model not in TRAVEL_MM:
            raise ValueError(f"Agilis model must be one of {sorted(TRAVEL_MM)}, got {model!r}")
        if step_size_um is not None and min(step_size_um) <= 0:
            raise ValueError(f"step sizes must be positive, got {step_size_um}")
        if backoff_steps < 1:
            raise ValueError(f"backoff_steps must be at least 1, got {backoff_steps}")
        self.hub = hub
        self.channel = channel
        self.axis = axis
        self._model = model
        self._travel_um = TRAVEL_MM[model] * UM_PER_MM
        nominal = NOMINAL_UM_PER_STEP[model]
        self._step = StepSize(*step_size_um) if step_size_um is not None else StepSize(nominal, nominal)
        self._step_known = step_size_um is not None
        self._backoff_steps = backoff_steps
        self._anchor: _Anchor | None = None  # None: not homed
        self._homing: threading.Thread | None = None
        self._stop_homing = threading.Event()
        self._homing_error: str | None = None
        hub.reserve_axis(channel, axis)
        try:
            if step_amplitude is not None:  # step_size_um, when given, is the step size at this amplitude
                self._set_amplitude(step_amplitude)
                self._step_known = step_size_um is not None
            self.hub.steps(channel, axis)  # the axis answers, and its count is known for reads from now on
        except Exception:
            hub.release_axis(channel, axis)
            raise

    # -- the linear axis API ----------------------------------------------------------------------------------------

    def _get_position(self) -> float:
        if self._anchor is None:
            return 0.0
        return self._position_at(self.hub.steps(self.channel, self.axis))

    @property
    def is_moving(self) -> bool:
        return self._is_homing or self.hub.state(self.channel, self.axis) != READY

    @property
    def scan_state(self) -> ScanState:
        return "idle"

    @property
    def fault(self) -> str | None:
        if self._is_homing:
            return None
        if self._homing_error is not None:
            return f"homing failed: {self._homing_error}"
        if self._anchor is None:
            return "not homed: home it after power-on"
        if not self._step_known:
            return "step size unknown since the step amplitude changed: home it with measure on"
        if self.hub.limit_active(self.channel, self.axis):
            return "limit switch closed"
        return None

    @property
    def limits(self) -> Span:
        backoff = self._backoff_steps * (self._step.forward + self._step.backward)
        return Span(0.0, self._travel_um - backoff)

    @property
    def abilities(self) -> list[ScanAbility]:
        return []

    @property
    def pins(self) -> list[Pin]:
        return []

    @property
    def resolution(self) -> AxisResolution:
        """1 average forward step. Single steps are not repeatable, so this is the size of a step, not the accuracy
        of a position."""
        return AxisResolution(move=self._step.forward)

    def _get_speed(self) -> float:
        return STEP_RATE_HZ * self._step.forward

    def _set_speed(self, value: float) -> None:
        if abs(value - self._get_speed()) > 1e-9 * max(1.0, value):
            raise ValueError(f"{self.id} steps at a fixed rate: its speed is {self._get_speed():g} µm/s")

    def _get_speed_range(self) -> Span:
        speed = self._get_speed()
        return Span(speed, speed)

    def _get_acceleration(self) -> float:
        """A piezo motor is at its step rate from its first step: full speed within 1 step period."""
        return self._get_speed() * STEP_RATE_HZ

    def _set_acceleration(self, value: float) -> None:
        if abs(value - self._get_acceleration()) > 1e-9 * max(1.0, value):
            raise ValueError(f"{self.id} has no settable acceleration")

    def _get_acceleration_range(self) -> Span:
        acceleration = self._get_acceleration()
        return Span(acceleration, acceleration)

    def move_to(self, position: float) -> None:
        if self._anchor is None:
            raise RuntimeError(f"{self.id} is not homed")
        steps_now = self.hub.steps(self.channel, self.axis)
        here = self._position_at(steps_now)
        distance = position - here
        size = self._step.forward if distance > 0 else self._step.backward
        steps = round(distance / size)
        self._anchor = _Anchor(um=here, steps=steps_now)
        if steps:
            self.hub.command(self.channel, self.axis, "PR", steps)

    def halt(self) -> None:
        self._stop_homing.set()
        self.hub.stop(self.channel, self.axis)

    def arm_steps(self, spacing: float, count: int, pin: str) -> float:
        raise NotImplementedError(f"{self.id} cannot step on pulses")

    def sweep(self, sweep: Sweep) -> Sweep:
        raise NotImplementedError(f"{self.id} cannot sweep")

    def run_up(self, speed: float) -> float:
        """No sweeps; a move reaches its step rate within 1 step."""
        return speed**2 / (2 * self._get_acceleration())

    def step_time(self, spacing: float) -> float:
        """The steps at the controller's step rate, plus the time between 2 commands."""
        size = self._step.forward if spacing > 0 else self._step.backward
        return abs(spacing) / size / STEP_RATE_HZ + _SETTLE_S

    # -- homing -----------------------------------------------------------------------------------------------------

    @action(
        label="Home",
        desc="Find the lower limit switch and make 0 just above it; with measure, also measure "
        "the step size across the whole travel",
    )
    def home(self, *, measure: bool | None = None, wait: bool = False, timeout_s: float | None = None) -> None:
        """Start homing, on a thread of its own. ``measure`` defaults to on when the step size is not known."""
        if self._is_homing:
            raise RuntimeError(f"{self.id} is already homing")
        measure = (not self._step_known) if measure is None else measure
        self._stop_homing.clear()
        self._homing_error = None
        self._homing = threading.Thread(target=self._home, args=(measure,), name=f"{self.id}-home", daemon=True)
        self._homing.start()
        if wait:
            self._homing.join(timeout_s)
            if self._homing.is_alive():
                raise TimeoutError(f"{self.id} still homes after {timeout_s} s")
            if self._homing_error is not None:
                raise AgilisHomingError(self._homing_error)

    def _home(self, measure: bool) -> None:
        ch, ax, hub = self.channel, self.axis, self.hub
        try:
            self._leave_limit()
            self._seek_limit(-SEEK_JOG)
            if measure:
                hub.zero(ch, ax)
                self._run("PR", self._backoff_steps)
                self._seek_limit(CALIBRATION_JOG)
                forward = hub.steps(ch, ax)
                hub.zero(ch, ax)
                self._run("PR", -self._backoff_steps)
                self._seek_limit(-CALIBRATION_JOG)
                backward = -hub.steps(ch, ax)
                self._step = self._measured(forward, backward)
                self._step_known = True
                self.log.info(
                    "%s: %d steps forward, %d back across %g mm: %.4f / %.4f µm per step",
                    self.id, forward, backward, self._travel_um / UM_PER_MM, self._step.forward, self._step.backward,
                )  # fmt: skip
            self._run("PR", self._backoff_steps)
            hub.zero(ch, ax)
            self._anchor = _Anchor(um=0.0, steps=0)
        except Exception as error:
            self._anchor = None
            self._homing_error = str(error)
            self.log.exception("%s: homing failed", self.id)

    def _measured(self, forward: int, backward: int) -> StepSize:
        """The step sizes from the steps counted across the travel, forward and backward."""
        if forward <= self._backoff_steps or backward <= self._backoff_steps:
            raise AgilisHomingError(f"counted {forward} steps forward and {backward} back across the travel")
        return StepSize(self._travel_um / forward, self._travel_um / backward)

    def _leave_limit(self) -> None:
        """Step off a closed limit switch, which ``MV`` cannot leave. ``PH`` does not say which switch it is, so try
        forward first, then backward."""
        for steps in (self._backoff_steps, -2 * self._backoff_steps):
            if not self.hub.limit_active(self.channel, self.axis):
                return
            self._run("PR", steps)
        if self.hub.limit_active(self.channel, self.axis):
            raise AgilisHomingError("the limit switch stays closed: the stage cannot step off it")

    def _seek_limit(self, jog: int) -> None:
        """Run ``MV`` to a limit and check that its switch closed."""
        self._run("MV", jog)
        if not self.hub.limit_active(self.channel, self.axis):
            raise AgilisHomingError(f"MV{jog} ended with the limit switch open")

    def _run(self, verb: str, value: int) -> None:
        """Send a motion command and wait until the axis is ready again."""
        if self._stop_homing.is_set():
            raise AgilisHomingError("stopped")
        self.hub.command(self.channel, self.axis, verb, value)
        time.sleep(_SETTLE_S)
        while self.hub.state(self.channel, self.axis) != READY:
            if self._stop_homing.is_set():
                break
            time.sleep(_POLL_S)
        if self._stop_homing.is_set():  # halt's ST also makes the axis ready: say why it stopped
            self.hub.stop(self.channel, self.axis)
            raise AgilisHomingError("stopped")

    @property
    def _is_homing(self) -> bool:
        return self._homing is not None and self._homing.is_alive()

    # -- Agilis settings and readings -------------------------------------------------------------------------------

    @property
    @fact(label="Model", desc="AG-LS25 (12 mm) or AG-LS25-27 (27 mm)")
    def model(self) -> str:
        return self._model

    @property
    @stream("slow", label="Homed")
    def homed(self) -> bool:
        return self._anchor is not None

    @property
    @stream("slow", label="Step size", desc="Average µm per step forward and backward")
    def step_size_um(self) -> tuple[float, float]:
        return (self._step.forward, self._step.backward)

    @property
    @stream(label="Step count", desc="The controller's steps forward minus backward since homing")
    def step_count(self) -> int:
        return self.hub.steps(self.channel, self.axis)

    @integer(minimum=1, maximum=50)
    @stream("slow", label="Step amplitude", desc="1-50; the step size follows it, so change it before homing")
    def step_amplitude(self) -> int:
        return abs(self.hub.query_int(self.channel, self.axis, "SU", "+?"))

    @step_amplitude.setter
    def step_amplitude(self, value: int) -> None:
        self._set_amplitude(value)

    def _set_amplitude(self, value: int) -> None:
        if self._is_homing:
            raise RuntimeError(f"{self.id} cannot change its step amplitude while it homes")
        if not 1 <= value <= 50:
            raise ValueError(f"the step amplitude must be 1..50, got {value}")
        self.hub.command(self.channel, self.axis, "SU", f"+{value}")
        self.hub.command(self.channel, self.axis, "SU", f"-{value}")
        self._step_known = False

    # -- lifecycle --------------------------------------------------------------------------------------------------

    def dispose(self) -> None:
        try:
            self.halt()
            if self._homing is not None:
                self._homing.join(timeout=2.0)
        finally:
            self.hub.release_axis(self.channel, self.axis)

    # -- helpers ----------------------------------------------------------------------------------------------------

    def _position_at(self, steps: int) -> float:
        anchor = self._anchor
        if anchor is None:
            return 0.0
        moved = steps - anchor.steps
        return anchor.um + moved * (self._step.forward if moved >= 0 else self._step.backward)


__all__ = ["AgilisHomingError", "AgilisLinearAxis", "StepSize"]
