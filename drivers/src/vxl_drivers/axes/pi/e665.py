"""PI E-665 closed-loop piezo axis with an E-816 computer interface."""

import math
from contextlib import ExitStack
from dataclasses import dataclass
from importlib import import_module
from time import monotonic
from typing import cast

from rigup.interface import action, fact, stream
from vxl_core.devices.axes.continuous.base import AxisResolution, ScanAbility, ScanState, Sweep
from vxl_core.devices.axes.continuous.linear import LinearAxis, LinearAxisController
from vxl_core.devices.base import Pin
from vxlib.vector import Span


@dataclass
class _PendingMove:
    target: float
    tolerance: float
    next_sample_at: float
    settled_samples: int = 0


class _PIE665Controller(LinearAxisController):
    @action(label="Home", desc="Start a move to the configured home position")
    def go_home(self) -> None:
        self.move_to(cast("PIE665Axis", self.device).home)


class PIE665Axis(LinearAxis, controller=_PIE665Controller):
    """A single closed-loop axis in the E-816 sensor's absolute coordinates, in µm.

    ``travel_um`` is the attached stage's travel. Software limits default to 0 and
    ``travel_um``. Home defaults to the midpoint between the limits. To connect over USB,
    supply a controller serial number or use the first controller detected. For RS-232,
    supply the numeric ``com_port`` and its ``baudrate``.
    """

    def __init__(
        self,
        device_id: str,
        *,
        travel_um: float,
        serial_number: str | None = None,
        com_port: int | None = None,
        baudrate: int = 115200,
        axis: str = "A",
        lower_limit: float | None = None,
        upper_limit: float | None = None,
        home: float | None = None,
        enable_servo: bool = True,
        poll_interval_s: float = 0.005,
        settle_tolerance_um: float = 0.25,
        settle_samples: int = 3,
        settle_time_s: float = 0.03,
    ) -> None:
        super().__init__(device_id=device_id)
        if not math.isfinite(travel_um) or travel_um <= 0:
            raise ValueError("travel_um must be finite and positive")
        if not math.isfinite(settle_time_s) or settle_time_s <= 0:
            raise ValueError("settle_time_s must be finite and positive")
        if not math.isfinite(poll_interval_s) or poll_interval_s <= 0:
            raise ValueError("poll_interval_s must be finite and positive")
        if not math.isfinite(settle_tolerance_um) or settle_tolerance_um < 0 or settle_samples < 1:
            raise ValueError("Settling needs a finite nonnegative tolerance and at least one sample")
        self._axis = axis
        self._travel_um = travel_um
        self._poll_interval_s = poll_interval_s
        self._settle_tolerance_um = settle_tolerance_um
        self._settle_samples = settle_samples
        self._settle_time_s = settle_time_s
        self._pending_move: _PendingMove | None = None

        low = 0.0 if lower_limit is None else lower_limit
        high = travel_um if upper_limit is None else upper_limit
        if not (math.isfinite(low) and math.isfinite(high) and low < high):
            raise ValueError("Software limits must be finite and lower_limit must be below upper_limit")
        self._limits = Span(low, high)
        self.home = self._limits.middle if home is None else home

        try:
            sdk = import_module("pipython")
        except ModuleNotFoundError as exc:
            if exc.name != "pipython":
                raise
            raise ImportError("PIE665Axis requires the vxl-drivers 'pi-piezo' extra") from exc

        self._dev = sdk.GCSDevice("E-816")
        with ExitStack() as opening:
            opening.callback(self.dispose)
            if com_port is not None:
                self._dev.ConnectRS232(comport=com_port, baudrate=baudrate)
            else:
                if serial_number is None:
                    found = self._dev.EnumerateUSB()
                    if not found:
                        raise RuntimeError("No PI E-816/E-665 controller found on USB")
                    serial_number = found[0]
                self._dev.ConnectUSB(serialnum=serial_number)

            available = self._dev.axes
            if axis not in available:
                raise ValueError(f"Axis '{axis}' not found on controller (available: {available})")
            self._idn = self._dev.qIDN().strip()
            self._serial_number = self._dev.read(f"SSN? {axis}").strip()
            if enable_servo:
                self.servo = True
            opening.pop_all()

    def _check_target(self, position: float) -> None:
        if not self._limits.low <= position <= self._limits.high:
            raise ValueError(f"Target {position} µm is outside limits [{self._limits.low}, {self._limits.high}] µm")

    def _get_position(self) -> float:
        return float(self._dev.qPOS(self._axis)[self._axis])

    def _start_move(self, target: float, here: float) -> None:
        self._dev.MOV(self._axis, target)
        # ONT can still describe the previous move. For a small step the old reading may
        # already be in tolerance, so require feedback at least halfway to the new target.
        distance = abs(target - here)
        tolerance = min(self._settle_tolerance_um, distance / 2) if distance else self._settle_tolerance_um
        self._pending_move = _PendingMove(target, tolerance, monotonic() + self._settle_time_s)

    @property
    def is_moving(self) -> bool:
        if not self.servo:
            return False
        move = self._pending_move
        if move is None:
            return not (self.on_target and abs(self.position - self.target) <= self._settle_tolerance_um)
        if not (self.on_target and abs(self.position - move.target) <= move.tolerance):
            move.settled_samples = 0
            return True
        now = monotonic()
        if now >= move.next_sample_at:
            move.settled_samples += 1
            if move.settled_samples >= self._settle_samples:
                self._pending_move = None
                return False
            move.next_sample_at = now + self._poll_interval_s
        return True

    @property
    def scan_state(self) -> ScanState:
        return "idle"

    @property
    def fault(self) -> str | None:
        return "piezo output saturated (overflow)" if self.overflow else None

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
        return AxisResolution()

    def _get_speed(self) -> float:
        """Full travel divided by the estimated settling time. The E-816 has no VEL command."""
        return self._travel_um / self._settle_time_s

    def _set_speed(self, value: float) -> None:
        self.log.warning("E-665/E-816 does not support setting speed; ignoring %s", value)

    def _get_speed_range(self) -> Span:
        speed = self._get_speed()
        return Span(speed, speed)

    def _get_acceleration(self) -> float:
        return self._get_speed() / self._settle_time_s

    def _set_acceleration(self, value: float) -> None:
        self.log.warning("E-665/E-816 does not support setting acceleration; ignoring %s", value)

    def _get_acceleration_range(self) -> Span:
        acceleration = self._get_acceleration()
        return Span(acceleration, acceleration)

    def move_to(self, position: float) -> None:
        self._check_target(position)
        if not self.servo:
            raise RuntimeError(f"Servo is off on axis {self._axis}; enable it before closed-loop moves")
        self._start_move(position, self.position)

    def halt(self) -> None:
        """Retarget to the measured position. The E-816 has no stop command."""
        if self.servo:
            here = self.position
            self._start_move(here, here)

    def arm_steps(self, spacing: float, count: int, pin: str) -> float:
        raise NotImplementedError(f"{self.id} cannot step on pulses")

    def sweep(self, sweep: Sweep) -> Sweep:
        raise NotImplementedError(f"{self.id} cannot sweep")

    def run_up(self, speed: float) -> float:
        raise NotImplementedError(f"{self.id} cannot sweep")

    def step_time(self, spacing: float) -> float:
        """Earliest settled read, including the confirmation samples, in seconds."""
        del spacing
        return self._settle_time_s + (self._settle_samples - 1) * self._poll_interval_s

    @property
    @stream("slow", label="Home Position", units="µm", desc="Where go_home moves to.")
    def home(self) -> float:
        return self._home_um

    @home.setter
    def home(self, position: float) -> None:
        self._check_target(position)
        self._home_um = position

    @property
    @fact(label="Controller ID")
    def idn(self) -> str:
        return self._idn

    @property
    @fact(label="Serial Number")
    def serial_number(self) -> str:
        return self._serial_number

    @property
    @stream(label="Servo", desc="Last servo state commanded through the E-816.")
    def servo(self) -> bool:
        return bool(self._dev.qSVO(self._axis)[self._axis])

    @servo.setter
    def servo(self, enabled: bool) -> None:
        if enabled and not self.servo:
            here = self.position
            self._dev.SVO(self._axis, True)
            self._start_move(here, here)
        elif not enabled:
            self._dev.SVO(self._axis, False)
            self._pending_move = None

    @property
    @stream(label="Piezo Voltage", units="V", desc="Output voltage of the amplifier.")
    def voltage(self) -> float:
        return float(self._dev.qVOL(self._axis)[self._axis])

    @property
    @stream(label="Overflow", desc="Whether the piezo output is saturated.")
    def overflow(self) -> bool:
        return bool(self._dev.qOVF(self._axis)[self._axis])

    @property
    @stream(label="Target Position", units="µm", desc="Closed-loop target position.")
    def target(self) -> float:
        return float(self._dev.qMOV(self._axis)[self._axis])

    @property
    @stream("fast", label="On Target")
    def on_target(self) -> bool:
        return bool(self._dev.qONT(self._axis)[self._axis])

    def dispose(self) -> None:
        if self._dev.connected:
            self._dev.CloseConnection()


__all__ = ["PIE665Axis"]
