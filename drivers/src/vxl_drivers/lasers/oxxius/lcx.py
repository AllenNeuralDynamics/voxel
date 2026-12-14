"""Oxxius LCX laser, and the combiner's modulator that is linked to its slot."""

from math import isfinite
from time import monotonic, sleep
from typing import ClassVar

from rigup.interface import stream
from vxl_core.devices.base import Pin
from vxl_core.devices.light import ControlMode, Laser, Modulator
from vxlib.vector import Span

from vxl_drivers.lasers.oxxius.hub import Cmd, Input, OxxiusError, OxxiusHub, Query


class OxxiusLCXLaser(Laser):
    """The LCX laser of 1 combiner slot, with its power in mW. It is slow to start: :meth:`on` starts it and waits
    out the startup delay, and :meth:`off` stops it.

    With ``fixed_power_mw`` its power cannot change, and no power command is ever sent. It has no pins: the wires go
    to the slot's :class:`OxxiusLCXModulator`."""

    unit: ClassVar[str] = "mW"

    def __init__(
        self,
        device_id: str,
        hub: OxxiusHub,
        prefix: str,
        wavelength: float,
        *,
        max_power_mw: float,
        min_power_mw: float = 0.0,
        fixed_power_mw: float | None = None,
        startup_delay_s: float = 0.0,
    ) -> None:
        super().__init__(device_id=device_id)
        if not all(isfinite(v) for v in (wavelength, min_power_mw, max_power_mw, startup_delay_s)):
            raise ValueError("Wavelength, power limits, and startup delay must be finite")
        if wavelength <= 0 or not 0 <= min_power_mw <= max_power_mw or max_power_mw <= 0:
            raise ValueError("Invalid wavelength or power limits")
        if startup_delay_s < 0:
            raise ValueError("Startup delay must be nonnegative")
        if fixed_power_mw is not None and (
            not isfinite(fixed_power_mw) or not min_power_mw <= fixed_power_mw <= max_power_mw
        ):
            raise ValueError("Fixed power must lie within the power limits")
        self._wavelength = wavelength
        self._fixed = fixed_power_mw
        low, high = (min_power_mw, max_power_mw) if fixed_power_mw is None else (fixed_power_mw, fixed_power_mw)
        self._range = Span(float(low), float(high))
        self._startup_delay_s = startup_delay_s
        self._enabled_at: float | None = None
        self._closed = False
        self._hub = hub
        self._prefix = hub.reserve(prefix, device_id, family="LCX")
        # A failure here keeps the reservation: when the laser cannot be stopped, nothing else must reuse the slot.
        self._hub.set_emission(self._prefix, False)
        self.log.info(f"Initialized LCX {self._prefix}: {wavelength} nm")

    @property
    def wavelength(self) -> float:
        return self._wavelength

    @property
    def power(self) -> float:
        self._ensure_open()
        if self._fixed is not None:
            return self._fixed
        return self._hub.number(self._prefix, Query.POWER_SETPOINT)

    @property
    def power_range(self) -> Span:
        return self._range

    @property
    def is_on(self) -> bool:
        """Whether the laser may emit. Use ``measured_power_mw`` for an optical reading."""
        return not self._closed and self._hub.emission(self._prefix)

    @property
    def control_mode(self) -> ControlMode:
        return "software"

    @property
    def pins(self) -> list[Pin]:
        return []

    def on(self) -> None:
        self._ensure_open()
        try:
            if not self.is_on:
                self._hub.set_emission(self._prefix, True)
                self._enabled_at = monotonic()
            self._wait_for_startup()
        except Exception as error:
            try:
                self.off()
            except Exception as cleanup_error:
                raise ExceptionGroup("LCX start and inhibition failed", [error, cleanup_error]) from None
            raise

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
        if self._fixed is not None:
            return
        # The LCX applies a new setpoint within about a second, and answers it with timeout10.
        self._hub.set_number(self._prefix, Cmd.POWER, Query.POWER_SETPOINT, round(value, 1), settle_s=3.0)

    def _set_control_mode(self, mode: ControlMode) -> None:
        self._ensure_open()
        if mode != "software":
            raise ValueError(f"{self.id} does only software control")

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

    def dispose(self) -> None:
        """Stop the laser and release its slot; the rig closes the hub."""
        if not self._closed:
            self.off()
            self._hub.release(self._prefix, self.id)
            self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("LCX laser is closed")


class OxxiusLCXModulator(Modulator):
    """Control the combiner's modulator of 1 LCX slot. Its software setpoint is a percentage of
    ``max_output_power_mw``. The driver retains that setpoint when off or under analog control.

    The combiner sets the power linked to the modulator (``PL<n>``) and switches its digital and analog inputs
    (``TTL<n>``, ``AM<n>``). Turning the modulator off switches both inputs off and links 0 mW. Analog control links
    full scale and lets the input set the level. The driver tracks the on/off state and supports software, digital,
    or analog control."""

    def __init__(self, device_id: str, hub: OxxiusHub, prefix: str, *, max_output_power_mw: float) -> None:
        super().__init__(device_id=device_id)
        if not isfinite(max_output_power_mw) or max_output_power_mw <= 0:
            raise ValueError("Output maximum must be finite and positive")
        self._full_scale = max_output_power_mw
        self._level = 0.0
        self._mode: ControlMode = "software"
        self._on = False
        self._closed = False
        self._hub = hub
        self._prefix = hub.reserve_modulator(prefix, device_id)
        try:
            self.off()
        except Exception:
            hub.release_modulator(self._prefix, device_id)
            raise

    @property
    def power(self) -> float:
        return self._level

    @property
    def power_range(self) -> Span:
        return Span(0.0, 100.0)

    @property
    def is_on(self) -> bool:
        return self._on

    @property
    def control_mode(self) -> ControlMode:
        return self._mode

    @property
    def pins(self) -> list[Pin]:
        return [
            Pin(name="ttl_in", direction="in", kind="digital"),
            Pin(name="analog_in", direction="in", kind="analog"),
        ]

    @property
    @stream(label="Linked Power", units="mW")
    def linked_power_mw(self) -> float:
        """The power the combiner lets through the modulator at full scale."""
        self._ensure_open()
        return self._hub.linked_power(self._prefix)

    def on(self) -> None:
        self._ensure_open()
        if self._on:
            return
        self._write_level()
        self._hub.set_input(self._prefix, Input.DIGITAL, self._mode == "digital")
        self._hub.set_input(self._prefix, Input.ANALOG, self._mode == "analog")
        self._on = True

    def off(self) -> None:
        if self._closed:
            return
        self._hub.set_input(self._prefix, Input.DIGITAL, False)
        self._hub.set_input(self._prefix, Input.ANALOG, False)
        self._hub.set_linked_power(self._prefix, 0.0)
        self._on = False

    def _set_power(self, value: float) -> None:
        self._ensure_open()
        self._level = value
        if self._on and self._mode != "analog":
            self._write_level()

    def _set_control_mode(self, mode: ControlMode) -> None:
        self._ensure_open()
        if mode == "mixed":
            raise ValueError(f"{self.id} does not do mixed control")
        if mode == self._mode:
            return
        was_on = self._on
        if was_on:
            self.off()
        self._mode = mode
        if was_on:
            self.on()

    def _write_level(self) -> None:
        """Link the level as a power in mW: the full scale in analog control, where a wire sets the level."""
        target = self._full_scale if self._mode == "analog" else self._full_scale * self._level / 100
        self._hub.set_linked_power(self._prefix, round(target, 1))

    def dispose(self) -> None:
        """Close the modulator and release it; the rig closes the hub."""
        if not self._closed:
            self.off()
            self._hub.release_modulator(self._prefix, self.id)
            self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("LCX modulator is closed")
