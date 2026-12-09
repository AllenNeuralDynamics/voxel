"""TOPTICA iBeam smart diode laser."""

import re
from contextlib import ExitStack
from enum import StrEnum
from math import isfinite
from typing import ClassVar

from rigup.interface import action, fact, number, stream
from vxlib.vector import Span

from vxl.devices.base import Pin
from vxl.devices.light import ControlMode, Laser

from .link import IBeamError, IBeamSmartLink

_WAVELENGTH = re.compile(r"-(\d{3,4})[A-Z]")
_WAVELENGTH_MATCH_NM = 5.0


class Check(StrEnum):
    CLIP = "sta clip"
    TEMPERATURE = "sta temp"
    SUPPLY = "sta supp"


_CHECK_OK = {Check.CLIP: "PASS", Check.TEMPERATURE: "PASS", Check.SUPPLY: "GOOD"}


class IBeamSmartLaser(Laser):
    """Control an iBeam smart with a bias channel and a power channel over serial."""

    unit: ClassVar[str] = "mW"

    def __init__(
        self,
        device_id: str,
        port: str,
        *,
        wavelength: float | None = None,
        max_power_mw: float | None = None,
        power_channel: int = 2,
        digital_modulation: bool = False,
        setpoint_tolerance_mw: float = 0.01,
        timeout_s: float = 2.0,
    ) -> None:
        super().__init__(device_id=device_id)
        if wavelength is not None and (isinstance(wavelength, bool) or not isfinite(wavelength) or wavelength <= 0):
            raise ValueError("wavelength must be finite and positive in nm")
        if max_power_mw is not None and (
            isinstance(max_power_mw, bool) or not isfinite(max_power_mw) or max_power_mw <= 0
        ):
            raise ValueError("max_power_mw must be finite and positive")
        if isinstance(power_channel, bool) or not isinstance(power_channel, int) or power_channel < 1:
            raise ValueError("power_channel must be a positive integer")
        if not isinstance(digital_modulation, bool):
            raise ValueError("digital_modulation must be true or false")
        if digital_modulation and power_channel != 2:
            raise ValueError("digital modulation gates power_channel 2 only")
        if not isfinite(setpoint_tolerance_mw) or setpoint_tolerance_mw <= 0:
            raise ValueError("setpoint tolerance must be finite and positive")
        self._power_channel = power_channel
        self._digital_modulation = digital_modulation
        self._has_ext_command = True
        self._tolerance_mw = setpoint_tolerance_mw
        self._closed = False
        self._link = IBeamSmartLink(port, timeout_s=timeout_s)
        with ExitStack() as cleanup:
            cleanup.callback(self._link.close)
            self._serial_number = self._link.serial_number()
            cleanup.callback(self.off)
            self.off()
            self._initialize(wavelength, max_power_mw)
            cleanup.pop_all()
        self.log.info(
            f"{self._serial_number} (firmware {self._firmware}): {self._wavelength:g} nm, "
            f"Pmax {self._pmax_mw:g} mW, limit {self._max_power_mw:g} mW"
        )

    def _initialize(self, wavelength: float | None, max_power_mw: float | None) -> None:
        link = self._link
        self._firmware = link.exchange("ver").single()
        reply = link.exchange("sh sat")
        satellite = reply.fields()
        try:
            self._pmax_mw = reply.quantity(satellite["Pmax"], "mW")
            channels = int(satellite["channels"])
        except (KeyError, ValueError):
            raise IBeamError("sh sat", f"invalid Pmax or channel count in {satellite!r}") from None
        if self._pmax_mw <= 0:
            raise IBeamError("sh sat", f"Pmax must be positive, got {self._pmax_mw} mW")
        if channels < 2:
            raise IBeamError("sh sat", f"driver requires channels 1 and 2, laser reports {channels}")
        if self._digital_modulation and channels != 2:
            raise ValueError("digital modulation requires a two-channel laser")
        if self._power_channel > channels:
            raise ValueError(f"power_channel must be 1 to {channels}, got {self._power_channel!r}")
        self._max_power_mw = min(self._pmax_mw, max_power_mw) if max_power_mw is not None else self._pmax_mw
        self._wavelength = self._resolve_wavelength(wavelength)
        try:
            external = link.state("sta ext")
        except IBeamError as error:
            if self._digital_modulation or error.code != "W-027":
                raise
            self._has_ext_command = False
        else:
            if external:
                self._write_control_mode("software")
        levels = link.levels()
        if len(levels) != channels or any(channel > channels for channel in levels):
            raise IBeamError("sh level pow", f"expected channels 1 through {channels}, got {sorted(levels)}")
        for channel, level in levels.items():
            if level > self._max_power_mw:
                self._set_channel_power(channel, self._max_power_mw)

    def _resolve_wavelength(self, configured: float | None) -> float:
        m = _WAVELENGTH.search(self._serial_number)
        reported = float(m[1]) if m else None
        if configured is None:
            if reported is None:
                raise ValueError(f"No wavelength in serial number {self._serial_number!r}; configure `wavelength`")
            return reported
        if reported is not None and abs(reported - configured) > _WAVELENGTH_MATCH_NM:
            raise ValueError(
                f"iBeam {self._serial_number} is a {reported:g} nm laser, but {configured} nm is configured"
            )
        return float(configured)

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("iBeam smart laser is closed")

    def _switch(self, on_command: str, off_command: str, query: str, on: bool) -> None:
        command = on_command if on else off_command
        with self._link.t.transaction():
            self._link.exchange(command)
            if self._link.state(query) != on:
                raise IBeamError(command, f"{query} does not read {'ON' if on else 'OFF'}")

    # ---- laser contract --------------------------------------------------------------------
    @property
    def wavelength(self) -> float:
        """From the serial number (``...-405HP...``), or as configured."""
        return self._wavelength

    @property
    def power(self) -> float:
        """The power channel's setpoint."""
        self._ensure_open()
        return self._link.channel_power(self._power_channel)

    @property
    def power_range(self) -> Span:
        return Span(0.0, self._max_power_mw)

    @property
    def is_on(self) -> bool:
        self._ensure_open()
        return self._link.state("sta la")

    @property
    def control_mode(self) -> ControlMode:
        self._ensure_open()
        return "digital" if self._has_ext_command and self._link.state("sta ext") else "software"

    @property
    def pins(self) -> list[Pin]:
        return [Pin(name="ttl_in", direction="in", kind="digital")] if self._digital_modulation else []

    def on(self) -> None:
        """Return when the diode reports ON. Optical settling depends on the laser."""
        self._ensure_open()
        with self._link.t.transaction():
            try:
                if self.control_mode == "digital":
                    self._check_digital_mode()
                elif not self._channel_enabled(self._power_channel):
                    self._set_channel_enabled(self._power_channel, True)
                if not self.is_on:
                    self._switch("la on", "la off", "sta la", True)
            except Exception as error:
                try:
                    self.off()
                except Exception as cleanup_error:
                    raise ExceptionGroup("iBeam enable and switch-off failed", [error, cleanup_error]) from None
                raise

    def off(self) -> None:
        if self._closed:
            return
        self._switch("la on", "la off", "sta la", False)

    def _set_power(self, value: float) -> None:
        self._ensure_open()
        self._set_channel_power(self._power_channel, value)

    def _set_channel_power(self, channel: int, value: float) -> None:
        if not isfinite(value) or not 0 <= value <= self._max_power_mw:
            raise ValueError(f"channel power must be in 0..{self._max_power_mw} mW, got {value}")
        setpoint = round(value, 3)
        if setpoint > self._max_power_mw:
            setpoint -= 0.001  # The wire represents whole µW. Never round above the cap.
        command = f"ch {channel} pow {setpoint:.3f}"
        with self._link.t.transaction():
            self._link.exchange(command)
            readback = self._link.channel_power(channel)
        if readback > self._max_power_mw or abs(readback - setpoint) > self._tolerance_mw:
            raise IBeamError(command, f"channel {channel} reads {readback} mW after setting {value} mW")

    def _set_control_mode(self, mode: ControlMode) -> None:
        self._ensure_open()
        if mode not in ("software", "digital"):
            raise ValueError(f"{self.id} does not do {mode} control")
        with self._link.t.transaction():
            if mode == "digital":
                self._check_digital_mode()
            if self.control_mode == mode:
                return
            was_on = self.is_on
            if was_on:
                self.off()
            self._write_control_mode(mode)
            if was_on:
                self.on()

    def _check_digital_mode(self) -> None:
        if not self._digital_modulation:
            raise ValueError("digital modulation requires a configured TTL input")
        if self.channel_1_enabled:
            raise ValueError("disable the bias channel before selecting digital modulation")

    def _write_control_mode(self, mode: ControlMode) -> None:
        self._switch("en ext", "di ext", "sta ext", mode == "digital")

    # ---- readings --------------------------------------------------------------------------
    @property
    @stream("fast", label="Estimated Power", units="mW")
    def measured_power_mw(self) -> float:
        """Estimated from the diode current and its P/I curve (the laser has no photodiode)."""
        self._ensure_open()
        return self._link.measurement("sh pow", "mW")

    @property
    @stream("slow", label="Diode Temperature", units="°C")
    def temperature_c(self) -> float:
        """Diode temperature."""
        self._ensure_open()
        return self._link.measurement("sh temp", "C")

    @property
    @stream("slow", label="Diode Current", units="mA")
    def diode_current_ma(self) -> float:
        self._ensure_open()
        return self._link.measurement("sh cur", "mA")

    @property
    @stream(label="Faults")
    def faults(self) -> list[str]:
        """Failed self-checks: clip (current limit reached), temperature, supply."""
        self._ensure_open()
        with self._link.t.transaction():
            replies = {check: self._link.exchange(check).single() for check in Check}
        return [f"{check.name.lower()}: {reply}" for check, reply in replies.items() if reply != _CHECK_OK[check]]

    @action(label="Reset Clip")
    def reset_clip(self) -> None:
        """Clear a latched clip (current limit) fault."""
        self._ensure_open()
        self._link.exchange("reset clip")

    @property
    @stream("slow", label="Uptime", units="s")
    def uptime_s(self) -> dict[str, int]:
        """Seconds powered up and with the laser on, from ``sh timer``."""
        self._ensure_open()
        found: dict[str, int] = {}
        for line in self._link.exchange("sh timer").lines:
            name, _, value = line.partition(":")
            found[{"PowerUP": "power", "LaserUP": "laser"}.get(name.strip(), name.strip())] = int(value.split()[0])
        return found

    # ---- other settings --------------------------------------------------------------------
    def _channel_enabled(self, channel: int) -> bool:
        self._ensure_open()
        return self._link.state(f"sta ch {channel}")

    def _set_channel_enabled(self, channel: int, on: bool) -> None:
        self._ensure_open()
        with self._link.t.transaction():
            if self.control_mode == "digital":
                if channel == 1 and on:
                    raise ValueError("the bias channel must stay disabled during digital modulation")
                if channel == 2:
                    raise ValueError("the TTL input controls channel 2 during digital modulation")
            self._switch(f"en {channel}", f"di {channel}", f"sta ch {channel}", on)

    @property
    @stream(label="Bias Channel Enabled")
    def channel_1_enabled(self) -> bool:
        return self._channel_enabled(1)

    @channel_1_enabled.setter
    def channel_1_enabled(self, value: bool) -> None:
        self._set_channel_enabled(1, value)

    @property
    @stream(label="Power Channel Enabled")
    def channel_2_enabled(self) -> bool:
        return self._channel_enabled(2)

    @channel_2_enabled.setter
    def channel_2_enabled(self, value: bool) -> None:
        self._set_channel_enabled(2, value)

    @number(minimum=0.0, maximum=lambda self: self._max_power_mw, step=0.001)
    @stream(label="Bias Power", units="mW")
    def channel_1_power_mw(self) -> float:
        self._ensure_open()
        return self._link.channel_power(1)

    @channel_1_power_mw.setter
    def channel_1_power_mw(self, value: float) -> None:
        self._ensure_open()
        self._set_channel_power(1, value)

    @number(minimum=0.0, maximum=lambda self: self._max_power_mw, step=0.001)
    @stream(label="Channel 2 Power", units="mW")
    def channel_2_power_mw(self) -> float:
        self._ensure_open()
        return self._link.channel_power(2)

    @channel_2_power_mw.setter
    def channel_2_power_mw(self, value: float) -> None:
        self._ensure_open()
        self._set_channel_power(2, value)

    @property
    @stream(label="FINE Enabled")
    def fine_enabled(self) -> bool:
        """TOPTICA's FINE mode for low-noise operation at low power, set by fine A and fine B."""
        self._ensure_open()
        return self._link.state("sta fine")

    @fine_enabled.setter
    def fine_enabled(self, value: bool) -> None:
        self._ensure_open()
        self._switch("fine on", "fine off", "sta fine", value)

    def _fine(self, which: str) -> float:
        reply = self._link.exchange("sh sat")
        return reply.quantity(reply.fields().get(f"fine {which}", ""), "%")

    def _set_fine(self, which: str, value: float) -> None:
        self._ensure_open()
        if not isfinite(value) or not 0 <= value <= 100:
            raise ValueError(f"fine {which} must be 0 to 100 %")
        command = f"fine {which} {value:.1f}"
        with self._link.t.transaction():
            self._link.exchange(command)
            readback = self._fine(which)
        if abs(readback - value) > 0.5:  # stored in 1/255 steps
            raise IBeamError(command, f"fine {which} reads {readback} % after setting {value} %")

    @number(minimum=0.0, maximum=100.0, step=0.1)
    @stream(label="FINE A", units="%")
    def fine_a_percent(self) -> float:
        self._ensure_open()
        return self._fine("a")

    @fine_a_percent.setter
    def fine_a_percent(self, value: float) -> None:
        self._set_fine("a", value)

    @number(minimum=0.0, maximum=100.0, step=0.1)
    @stream(label="FINE B", units="%")
    def fine_b_percent(self) -> float:
        self._ensure_open()
        return self._fine("b")

    @fine_b_percent.setter
    def fine_b_percent(self, value: float) -> None:
        self._set_fine("b", value)

    # ---- identity --------------------------------------------------------------------------
    @property
    @fact(label="Current Limits", units="mA")
    def current_limits_ma(self) -> dict[str, float]:
        """WARN, SOFT, CLIP and POTI current limits (``sh limit``)."""
        self._ensure_open()
        reply = self._link.exchange("sh limit")
        return {name: reply.quantity(value, "mA") for name, value in reply.fields().items()}

    @property
    @fact(label="Serial Number")
    def serial_number(self) -> str:
        return self._serial_number

    @property
    @fact(label="Firmware Version")
    def firmware_version(self) -> str:
        return self._firmware

    @property
    @fact(label="Maximum Power", units="mW")
    def max_power_mw(self) -> float:
        """The laser's Pmax, or the lower configured ``max_power_mw``."""
        return self._max_power_mw

    def dispose(self) -> None:
        """Release the port even if switch-off cannot be confirmed."""
        with self._link.t.transaction():
            if self._closed:
                return
            try:
                self.off()
            finally:
                self._link.close()
                self._closed = True
