"""Oxxius LBX laser, with calibrated current control for digital mode."""

from itertools import pairwise
from math import isclose, isfinite
from time import monotonic, sleep
from typing import Any, ClassVar, Never

from numpy.polynomial import Polynomial
from rigup.interface import stream
from vxl_core.devices.base import Pin
from vxl_core.devices.light import ControlMode, Laser
from vxlib.calibration import CalibrationModel, PiecewiseLinearCalibration, calibration_adapter
from vxlib.vector import Span

from vxl_drivers.lasers.oxxius.hub import Cmd, OxxiusError, OxxiusHub, Query


class OxxiusLBXLaser(Laser):
    """One LBX slot of an Oxxius combiner, with its power in mW at the laser head, as the laser reads it. :meth:`on`
    waits out the startup delay.

    In software and analog control the laser holds that reading. In digital control it holds a current, in percent of
    its nominal current, and ``current_calibration`` turns a power into that current. `vxl-calibrate-lbx` measures it
    from the laser's reading, so a power gives the same light in every control mode. The laser changes its control
    mode only while it is off, so a change while it is on turns it off, changes the mode, and turns it on again. It
    does not do mixed control."""

    unit: ClassVar[str] = "mW"

    def __init__(
        self,
        device_id: str,
        hub: OxxiusHub,
        prefix: str,
        wavelength: float,
        *,
        current_calibration: CalibrationModel | dict[str, Any],
        startup_delay_s: float = 0.0,
    ) -> None:
        super().__init__(device_id=device_id)
        if not all(isfinite(v) for v in (wavelength, startup_delay_s)) or wavelength <= 0 or startup_delay_s < 0:
            raise ValueError("wavelength must be positive and startup delay nonnegative")
        self._calibration = calibration_adapter.validate_python(current_calibration)
        self._minimum, self._maximum = calibration_limits(self._calibration)
        self._wavelength = wavelength
        self._startup_delay_s = startup_delay_s
        self._enabled_at: float | None = None
        self._closed = False
        self._hub = hub
        self._prefix = hub.reserve(prefix, device_id, family="LBX")
        try:
            self._initialize()
        except Exception as error:
            try:
                self._hub.set_emission(self._prefix, False)
            except Exception as cleanup_error:
                raise ExceptionGroup("LBX initialization and inhibition failed", [error, cleanup_error]) from None
            hub.release(self._prefix, device_id)
            raise

    def _initialize(self) -> None:
        self._hub.set_emission(self._prefix, False)
        self._maximum = min(self._maximum, self._hub.number(self._prefix, Query.MAX_POWER))
        if not self._minimum < self._maximum:
            raise ValueError("Calibration and laser power limits do not overlap")
        self._setpoint_mw = min(max(self._hub.number(self._prefix, Query.POWER_SETPOINT), self._minimum), self._maximum)
        self._write_control_mode("software")

    @property
    def wavelength(self) -> float:
        return self._wavelength

    @property
    @stream(label="Current Setpoint", units="%")
    def current_setpoint_percent(self) -> float:
        """The current the laser holds in digital control, in percent of its nominal current."""
        self._ensure_open()
        return self._hub.number(self._prefix, Query.CURRENT_SETPOINT)

    @property
    def power(self) -> float:
        """The saved power, also in digital control, where the laser gets a current."""
        self._ensure_open()
        return self._setpoint_mw

    @property
    def power_range(self) -> Span:
        return Span(self._minimum, self._maximum)

    @property
    def is_on(self) -> bool:
        return not self._closed and self._hub.emission(self._prefix)

    @property
    def control_mode(self) -> ControlMode:
        self._ensure_open()
        analog, digital, current = self._hub.flags(self._prefix, Query.ANALOG, Query.DIGITAL, Query.CURRENT_CONTROL)
        if (analog and digital) or current != digital:
            raise OxxiusError(f"{self._prefix} modulation and regulation were changed outside this driver")
        return "analog" if analog else "digital" if digital else "software"

    @property
    def pins(self) -> list[Pin]:
        return [
            Pin(name="ttl_in", direction="in", kind="digital"),
            Pin(name="analog_in", direction="in", kind="analog"),
        ]

    def on(self) -> None:
        self._ensure_open()
        try:
            if not self.is_on:
                self._write_power(self._setpoint_mw, self.control_mode)
                self._hub.set_emission(self._prefix, True)
                self._enabled_at = monotonic()
            self._wait_for_startup()
        except Exception as error:
            self._stop_after_failure(error)

    def _wait_for_startup(self) -> None:
        """Wait out what is left of the startup delay, then check the laser is still allowed to emit."""
        if self._enabled_at is None:
            self._enabled_at = monotonic()
        if (remaining := self._startup_delay_s - (monotonic() - self._enabled_at)) > 0:
            sleep(remaining)
        if not self.is_on:
            raise OxxiusError(f"{self._prefix} lost its emission permission during startup")

    def off(self) -> None:
        if not self._closed:
            self._hub.set_emission(self._prefix, False)
            self._enabled_at = None

    def _set_power(self, value: float) -> None:
        self._ensure_open()
        try:
            self._write_power(value, self.control_mode)
        except Exception as error:
            self._stop_after_failure(error)
        self._setpoint_mw = value

    def _set_control_mode(self, mode: ControlMode) -> None:
        self._ensure_open()
        if mode == "mixed":
            raise ValueError(f"{self.id} does not do mixed control")
        if self.control_mode == mode:
            return
        was_on = self.is_on
        self._write_control_mode(mode)
        if was_on:
            self.on()

    def _write_control_mode(self, mode: ControlMode) -> None:
        """Turn the laser off, then set its regulation, its power and its inputs for ``mode``. The laser takes digital
        modulation only in current regulation, so regulation is set first."""
        try:
            self._hub.set_emission(self._prefix, False)
            self._hub.set_flag(self._prefix, Cmd.DIGITAL, Query.DIGITAL, False)
            self._hub.set_flag(self._prefix, Cmd.ANALOG, Query.ANALOG, False)
            self._hub.set_flag(self._prefix, Cmd.CURRENT_CONTROL, Query.CURRENT_CONTROL, mode == "digital")
            self._write_power(self._setpoint_mw, mode)
            self._hub.set_flag(self._prefix, Cmd.DIGITAL, Query.DIGITAL, mode == "digital")
            self._hub.set_flag(self._prefix, Cmd.ANALOG, Query.ANALOG, mode == "analog")
        except Exception as error:
            self._stop_after_failure(error)

    @property
    @stream("fast", label="Measured Power", units="mW")
    def measured_power_mw(self) -> float:
        self._ensure_open()
        return self._hub.number(self._prefix, Query.POWER)

    @property
    @stream("slow", label="Base Plate Temperature", units="°C")
    def temperature_c(self) -> float:
        self._ensure_open()
        return self._hub.number(self._prefix, Query.TEMPERATURE)

    def _write_power(self, value: float, mode: ControlMode) -> None:
        if mode == "digital":
            current = round(self._calibration.inverse(value), 1)
            if not self._calibration.domain[0] <= current <= self._calibration.domain[1]:
                raise ValueError("Rounded current lies outside the calibrated interval")
            self._hub.set_number(self._prefix, Cmd.CURRENT, Query.CURRENT_SETPOINT, current)
        else:
            self._hub.set_number(self._prefix, Cmd.POWER, Query.POWER_SETPOINT, round(value, 1))

    def _stop_after_failure(self, error: Exception) -> Never:
        try:
            self.off()
        except Exception as cleanup_error:
            raise ExceptionGroup("LBX operation and inhibition failed", [error, cleanup_error]) from None
        raise error

    def dispose(self) -> None:
        """Turn the laser off and release its slot; the rig closes the hub."""
        if not self._closed:
            self.off()
            self._hub.release(self._prefix, self.id)
            self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("LBX laser is closed")


def calibration_limits(mapping: CalibrationModel) -> tuple[float, float]:
    """The power at each end of a ``current_calibration``'s domain. Requires an increasing, unambiguous response over
    a representable current interval, as the laser does when it is built."""
    lower, upper = mapping.domain
    if not 0 <= lower < upper <= 100:
        raise ValueError("Current calibration domain must lie in 0..100 percent")
    if any(not isclose(v, round(v, 1), rel_tol=0, abs_tol=1e-9) for v in mapping.domain):
        raise ValueError("Current calibration endpoints must use 0.1 percent increments")
    if isinstance(mapping, PiecewiseLinearCalibration):
        knots = [lower, *(x for x, _ in mapping.points if lower < x < upper), upper]
    else:
        roots = [r.real for r in map(complex, Polynomial(mapping.coefficients).deriv().roots()) if abs(r.imag) < 1e-9]
        knots = [lower, *sorted({r for r in roots if lower < r < upper}), upper]
    values = [mapping.forward(x) for x in knots]
    if values[0] < 0 or not all(a < b for a, b in pairwise(values)):
        raise ValueError("Current calibration must be strictly increasing with nonnegative optical power")
    return values[0], values[-1]
