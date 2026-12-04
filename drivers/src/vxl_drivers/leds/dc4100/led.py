"""One LED channel of a DC4100 / DC4104, as a light source whose power is its drive current in mA."""

from math import isfinite
from typing import ClassVar

from rigup.interface import fact, number, stream
from vxlib.vector import Span

from vxl.devices.base import Pin
from vxl.devices.light import ControlMode, Laser
from vxl_drivers.leds.dc4100.box import MAX_CURRENT_MA, DC4100Error, HeadType, OperationMode
from vxl_drivers.leds.dc4100.hub import DC4100Hub

_WAVELENGTH_MATCH_NM = 5.0
# software: constant-current mode, the setpoint drives the LED while its output is on.
# analog: external mode, the channel's modulation input sets the current (up to the user limit) while output is on.
_MODES: dict[ControlMode, OperationMode] = {
    "software": OperationMode.CONSTANT_CURRENT,
    "analog": OperationMode.EXTERNAL,
}


class DC4100LED(Laser):
    """Borrow one channel (1-4, as on the front panel) of a :class:`DC4100Hub`.

    It is a :class:`~vxl.devices.light.Laser` so the instrument can use it as a light source, but its power is the
    LED's drive current in mA (``unit``), not an optical power: the DC4100 sets current and cannot measure light.
    :meth:`set_power` sets the constant-current setpoint (whole mA, from 0 up to the user limit
    ``current_limit_ma``, which is the top of ``power_range``); ``current_percent`` gives the setpoint as a percentage
    of that limit. :meth:`on` switches the channel's output on (an LED needs no warm-up) and :meth:`off` switches it
    off.

    It does software and analog control, so it has only an analog pin, ``analog_in``: the channel's modulation input.
    The operation mode is shared by all four channels, so a change of the control mode is refused while another
    channel is on; when this channel is on, it is switched off for the change and on again.

    ``wavelength`` (nm) is required unless the LED head stores one; heads without identification memory (the
    DC4104's own type 255) report 0. When both are known they must agree within 5 nm.
    """

    unit: ClassVar[str] = "mA"

    def __init__(self, device_id: str, hub: DC4100Hub, channel: int, wavelength: float | None = None) -> None:
        super().__init__(device_id=device_id)
        if isinstance(channel, bool) or not isinstance(channel, int):
            raise ValueError("channel must be an integer from 1 to 4")
        if wavelength is not None and (isinstance(wavelength, bool) or not isfinite(wavelength) or wavelength <= 0):
            raise ValueError("wavelength must be finite and positive in nm")
        self._hub = hub
        self._channel = channel
        self._closed = False
        hub.reserve(channel, device_id)
        try:
            self._wavelength = self._resolve_wavelength(wavelength)
            self.off()
        except Exception:
            hub.release(channel, device_id)
            raise
        self.log.info(f"DC4100 channel {channel}: {self._wavelength:g} nm, limit {self.current_limit_ma:g} mA")

    def _resolve_wavelength(self, configured: float | None) -> float:
        stored = self._hub.box.wavelength_nm(self._channel)
        if configured is None:
            if stored <= 0:
                raise ValueError(
                    f"The LED head on DC4100 channel {self._channel} stores no wavelength; configure `wavelength`"
                )
            return stored
        if stored > 0 and abs(stored - configured) > _WAVELENGTH_MATCH_NM:
            raise ValueError(
                f"The LED head on DC4100 channel {self._channel} reports {stored} nm, but {configured} nm is configured"
            )
        return float(configured)

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError(f"DC4100 LED {self.id} is closed")

    # ---- light source contract ---------------------------------------------------------------
    @property
    def wavelength(self) -> float:
        return self._wavelength

    @property
    def power(self) -> float:
        """The constant-current setpoint in mA; it applies in software (constant-current) control."""
        self._ensure_open()
        return float(self._hub.cached(self._channel, "current_ma"))

    @property
    def power_range(self) -> Span:
        """0 mA up to the user current limit, ``current_limit_ma``."""
        self._ensure_open()
        return Span(0.0, float(self._hub.cached(self._channel, "limit_ma")))

    @property
    def is_on(self) -> bool:
        """Whether the channel's output is on (cached by the hub; every write through the hub refreshes it)."""
        if self._closed or self._hub.confirmed_off():
            return False
        return bool(self._hub.cached(self._channel, "output"))

    @property
    def control_mode(self) -> ControlMode:
        mode = self._hub.cached("unit", "mode")
        for control, operation in _MODES.items():
            if mode == operation:
                return control
        raise DC4100Error("M?", f"the unit is in {OperationMode(mode).name} mode, set outside this driver")

    @property
    def pins(self) -> list[Pin]:
        return [Pin(name="analog_in", direction="in", kind="analog")]

    def on(self) -> None:
        """Switch the channel's output on; idempotent. In the unit's single selection mode this switches the other
        channels off."""
        self._ensure_open()
        try:
            self._switch_on()
        except Exception as error:
            try:
                self.off()
            except Exception as cleanup_error:
                raise ExceptionGroup("DC4100 enable and switch-off failed", [error, cleanup_error]) from None
            raise

    def _switch_on(self) -> None:
        if not self._hub.set_output(self._channel, True):
            status = self._hub.status
            faults = status.channel_faults(self._channel) + status.unit_faults()
            raise DC4100Error(f"O {self._channel - 1} 1", f"channel {self._channel} did not switch on {faults}")

    def off(self) -> None:
        if self._closed or self._hub.confirmed_off():
            return
        if self._hub.set_output(self._channel, False):
            raise DC4100Error(f"O {self._channel - 1} 0", f"channel {self._channel} did not switch off")

    def _set_power(self, value: float) -> None:
        """Whole mA only: the value is rounded, and the unit's readback must match."""
        self._ensure_open()
        if not isfinite(value):
            raise ValueError("current must be finite")
        target = round(value)
        if (readback := self._hub.set_current_ma(self._channel, target)) != target:
            raise DC4100Error(
                f"CC {self._channel - 1} {target}", f"setpoint reads {readback} mA after setting {target}"
            )

    def _set_control_mode(self, mode: ControlMode) -> None:
        """Set the unit's operation mode; it applies to all four channels, so every other output must be off."""
        self._ensure_open()
        if mode not in _MODES:
            raise ValueError(f"{self.id} does not do {mode} control")
        if self._hub.cached("unit", "mode") == _MODES[mode]:
            return
        was_on = self.is_on
        self._hub.set_operation_mode(_MODES[mode], restart=self._channel)
        if was_on and not self.is_on:
            raise DC4100Error(f"O {self._channel - 1} 1", f"channel {self._channel} did not switch back on")

    # ---- current -----------------------------------------------------------------------------
    @number(minimum=0.0, maximum=100.0)
    @stream(label="Current", units="%")
    def current_percent(self) -> float:
        """The current setpoint in percent of the user limit (1 mA resolution)."""
        limit = self._hub.cached(self._channel, "limit_ma")
        return 100.0 * self._hub.cached(self._channel, "current_ma") / limit if limit > 0 else 0.0

    @current_percent.setter
    def current_percent(self, value: float) -> None:
        self.set_power(value / 100.0 * self._hub.cached(self._channel, "limit_ma"))

    @number(minimum=0.0, maximum=lambda self: float(self._hub.cached(self._channel, "max_limit_ma")), step=1.0)
    @stream("slow", label="Current Limit", units="mA")
    def current_limit_ma(self) -> float:
        """User current limit: the most the setpoint (or the analog input) can drive, and the top of
        ``power_range``. Lowering it below the setpoint lowers the setpoint to it."""
        self._ensure_open()
        return float(self._hub.cached(self._channel, "limit_ma"))

    @current_limit_ma.setter
    def current_limit_ma(self, value: float) -> None:
        self._ensure_open()
        self._hub.set_limit_ma(self._channel, round(value))

    @number(minimum=0.0, maximum=float(MAX_CURRENT_MA), step=1.0)
    @stream("slow", label="Maximum Current Limit", units="mA")
    def max_current_limit_ma(self) -> float:
        """The LED's rating, which caps the user limit. A head with memory sets it; a value written here lasts until
        the unit is switched off."""
        self._ensure_open()
        return float(self._hub.cached(self._channel, "max_limit_ma"))

    @max_current_limit_ma.setter
    def max_current_limit_ma(self, value: float) -> None:
        self._ensure_open()
        self._hub.set_max_limit_ma(self._channel, round(value))

    # ---- channel information ---------------------------------------------------------------
    @property
    @fact(label="Channel")
    def channel(self) -> int:
        return self._channel

    @property
    @stream("slow", label="Brightness", units="%")
    def brightness_percent(self) -> float:
        """The front panel's brightness-mode level (% of the limit); not used by this driver."""
        return self._hub.box.brightness_percent(self._channel)

    @property
    @fact(label="Forward Bias", units="V")
    def forward_bias_v(self) -> float:
        """Stored in the LED head; 0 when the head has none."""
        return self._hub.box.forward_bias_v(self._channel)

    @property
    @fact(label="Head Name")
    def head_name(self) -> str:
        return self._hub.box.head_name(self._channel)

    @property
    @fact(label="Head Serial Number")
    def head_serial_number(self) -> str:
        return self._hub.box.head_serial_number(self._channel)

    @property
    @fact(label="Head Type")
    def head_type(self) -> str:
        head = self._hub.box.head_type(self._channel)
        return head.name if isinstance(head, HeadType) else str(head)

    @property
    @stream(label="LED Connected")
    def led_connected(self) -> bool:
        return not self._hub.status.no_led(self._channel)

    @property
    @stream(label="Faults")
    def faults(self) -> list[str]:
        """This channel's and the unit's conditions from the status register."""
        status = self._hub.status
        return status.unit_faults() + status.channel_faults(self._channel)

    def dispose(self) -> None:
        """Switch the channel off and release it; the rig closes the hub."""
        if self._closed:
            return
        self.off()
        self._hub.release(self._channel, self.id)
        self._closed = True
