"""TOPTICA iBeam smart diode laser over serial (115200 baud, FTDI USB port); one laser per port, no hub.

The command set below comes from TOPTICA's TOPAS iBeam smart software and Micro-Manager's iBeamSmartCW adapter,
and was checked on an iBEAM-SMART-CD-405HP4X (firmware iBPs-001A01-05, two channels, Pmax 400 mW)::

    la on | la off           / sta la        laser diode on / off                         ON | OFF
    en n | di n              / sta ch n      enable / disable channel n (1: bias, 2: power)
    ch n pow P               / sh level pow  channel n power setpoint, mW                 "CH2, PWR:  2.000 mW"
    en ext | di ext          / sta ext       external digital modulation input
    fine on | fine off       / sta fine      FINE (low-noise low-power) mode; "fine a %" / "fine b %"
    sh pow                   power from the diode's P/I curve (no photodiode)            "PIC  = 002303 uW"
    sh cur                   diode current                                                "LDC  = 033.0 mA"
    sh temp                  diode temperature                                            "TEMP = 025.0  C"
    sh timer / sh limit      power-up and laser-on seconds / current limits (WARN, SOFT, CLIP, POTI)
    sta clip / sta temp / sta supp     PASS / PASS / GOOD;  reset clip
    sh sat / sh sys / sh data          configuration dumps ("Pmax:   400 mW", "fine a: ... -> 100.0 %")
    id / ver                 serial number ("SN: iBEAM-SMART-CD-405HP4X-18328") / firmware
    echo off, prom on        no command echo; "CMD> " after each reply (this driver's frame end)

Each reply is ``\\r\\n<lines>\\r\\nCMD> ``, about 16 ms. A refused command answers ``%SYS-W-027, command unknown``
or ``%SYS-E-103, channel limit``; ``%SYS-I-...`` lines are information (the "gabby" talk mode adds them).

Example entry in a rig's devices mapping::

    laser_405:
      target: vxl_drivers.lasers.ibeam_smart.IBeamSmartLaser
      init: {port: COM14, max_power_mw: 50}      # wavelength is read from the serial number

Close TOPAS first: the port can be opened once. Not yet verified on hardware (only read-only commands have been
run; switching emission needs a safe beam path): the replies to ``la on`` / ``en`` / ``fine`` writes, how long the
"slow" laser-on ramp takes (``startup_delay_s`` covers it), what the laser does with a power above Pmax (the
driver refuses it first), and what the external digital input switches.

Hardware tests: ``IBEAM_PORT=COM14`` runs the read-only ones; ``IBEAM_ALLOW_EMISSION=1`` as well switches the laser
(beam path safe), see ``drivers/tests/test_ibeam_smart_hardware.py``.
"""

import re
from enum import StrEnum
from math import isfinite
from time import monotonic, sleep
from typing import ClassVar

from rigup.interface import action, fact, number, stream
from serial import SerialException
from vxlib.vector import Span

from vxl.devices.base import Pin
from vxl.devices.light import ControlMode, Laser
from vxl_drivers.serial import SerialTransport

BAUD = 115200
PROMPT = b"CMD> "
_SYS = re.compile(r"%SYS-([IWEF])-(\d{3}),?\s*(.*)")
_NUMBER_UNIT = re.compile(r"=\s*([-+]?\d+(?:\.\d+)?)\s*(uW|mW|mA|C)\b")
_LEVEL = re.compile(r"CH(\d+),\s*PWR:\s*([-+]?\d+(?:\.\d+)?)\s*mW")
_WAVELENGTH = re.compile(r"-(\d{3,4})[A-Z]")
_WAVELENGTH_MATCH_NM = 5.0
_STARTUP_TIMEOUT_S = 10.0
_POLL_S = 0.1


class IBeamError(ConnectionError):
    """A refused command (``%SYS-W`` / ``%SYS-E``), a missing reply, or a failed readback."""

    def __init__(self, command: str, message: str, code: str | None = None) -> None:
        self.command = command
        self.code = code
        super().__init__(f"iBeam smart {command!r}: {message}")


class Reply:
    """The text lines of one reply, without the echo and ``%SYS-I`` information lines."""

    def __init__(self, command: str, raw: str) -> None:
        self.command = command
        self.lines: list[str] = []
        self.info: list[str] = []
        for line in (part.strip() for part in raw.splitlines()):
            if not line or line == command:
                continue
            if (m := _SYS.fullmatch(line)) is None:
                self.lines.append(line)
            elif m[1] == "I":
                self.info.append(line)
            else:
                raise IBeamError(command, m[3] or line, f"{m[1]}-{m[2]}")

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def single(self) -> str:
        if len(self.lines) != 1:
            raise IBeamError(self.command, f"expected one line, got {self.lines!r}")
        return self.lines[0]

    def fields(self) -> dict[str, str]:
        """``key: value`` lines (the configuration dumps); the value after ``->`` when there is one."""
        found: dict[str, str] = {}
        for line in self.lines:
            key, sep, value = line.partition(":")
            if sep:
                found.setdefault(key.strip(), value.split("->")[-1].strip())
        return found


class IBeamSmartLink:
    """The serial exchange with one iBeam smart; no state changes beyond echo and prompt settings."""

    def __init__(self, port: str, *, timeout_s: float = 2.0) -> None:
        self.port = port
        self.t = SerialTransport(port, baud=BAUD, timeout=timeout_s)
        try:
            self.t.ser.write_timeout = timeout_s
            # A prompt switched off would leave no frame end, so switch it on before relying on it.
            self.t.write(b"\r\nprom on\r\n")
            self.t.drain_input(quiet_s=0.2)
            self.exchange("echo off")
        except Exception:
            self.t.close()
            raise

    def exchange(self, command: str) -> Reply:
        with self.t.transaction() as port:
            self.t.drain_input()
            try:
                port.write(f"{command}\r\n".encode("ascii"))
                raw = port.read_until(PROMPT, size=65536)
            except SerialException as e:
                raise IBeamError(command, f"serial error: {e}") from e
        if not raw.endswith(PROMPT):
            raise IBeamError(command, f"no prompt from {self.port}; check the port and that TOPAS is closed")
        return Reply(command, raw[: -len(PROMPT)].decode("ascii", errors="replace"))

    def state(self, command: str) -> bool:
        """``sta ...`` queries: ON / OFF."""
        value = self.exchange(command).single().upper()
        if value not in ("ON", "OFF"):
            raise IBeamError(command, f"expected ON or OFF, got {value!r}")
        return value == "ON"

    def measurement(self, command: str, unit: str) -> float:
        """``sh pow`` / ``sh cur`` / ``sh temp``: ``NAME = value unit``, returned in ``unit``."""
        reply = self.exchange(command)
        m = _NUMBER_UNIT.search(reply.text)
        if m is None:
            raise IBeamError(command, f"no value in {reply.text!r}")
        value = float(m[1])
        if m[2] == "uW" and unit == "mW":
            value /= 1000.0
        elif m[2] != unit:
            raise IBeamError(command, f"reply in {m[2]}, expected {unit}")
        return value

    def levels(self) -> dict[int, float]:
        """Channel power setpoints in mW (``sh level pow``)."""
        reply = self.exchange("sh level pow")
        levels = {int(ch): float(p) for ch, p in _LEVEL.findall(reply.text)}
        if not levels:
            raise IBeamError("sh level pow", f"no channel levels in {reply.text!r}")
        return levels

    def close(self) -> None:
        self.t.close()


class Check(StrEnum):
    CLIP = "sta clip"
    TEMPERATURE = "sta temp"
    SUPPLY = "sta supp"


_CHECK_OK = {Check.CLIP: "PASS", Check.TEMPERATURE: "PASS", Check.SUPPLY: "GOOD"}


class IBeamSmartLaser(Laser):
    """A TOPTICA iBeam smart, with its power in mW.

    :meth:`on` switches the diode on (``la on``) and waits ``startup_delay_s``; :meth:`off` switches it off. Opening
    the driver switches it off. ``power`` is the power channel's setpoint (channel 2, the main channel; channel 1 is
    the bias). ``max_power_mw`` caps it below the laser's own Pmax. Software control leaves the external input off;
    digital control enables it (``en ext``), so its TTL input switches the light. A control mode change while the
    laser is on turns it off, changes the mode, and turns it on again. It has no analog input.
    """

    unit: ClassVar[str] = "mW"

    def __init__(
        self,
        device_id: str,
        port: str,
        *,
        wavelength: float | None = None,
        max_power_mw: float | None = None,
        power_channel: int = 2,
        startup_delay_s: float = 0.0,
        setpoint_tolerance_mw: float = 0.01,
        timeout_s: float = 2.0,
    ) -> None:
        super().__init__(device_id=device_id)
        if wavelength is not None and (isinstance(wavelength, bool) or not isfinite(wavelength) or wavelength <= 0):
            raise ValueError("wavelength must be finite and positive in nm")
        if max_power_mw is not None and (not isfinite(max_power_mw) or max_power_mw <= 0):
            raise ValueError("max_power_mw must be finite and positive")
        if not isfinite(startup_delay_s) or startup_delay_s < 0:
            raise ValueError("startup delay must be finite and nonnegative")
        if not isfinite(setpoint_tolerance_mw) or setpoint_tolerance_mw <= 0:
            raise ValueError("setpoint tolerance must be finite and positive")
        self._power_channel = power_channel
        self._startup_delay_s = startup_delay_s
        self._tolerance_mw = setpoint_tolerance_mw
        self._enabled_at: float | None = None
        self._closed = False
        self._link = IBeamSmartLink(port, timeout_s=timeout_s)
        try:
            self._initialize(wavelength, max_power_mw)
        except Exception as error:
            try:
                self._link.exchange("la off")
            except Exception as cleanup_error:
                raise ExceptionGroup("iBeam initialization and switch-off failed", [error, cleanup_error]) from None
            finally:
                self._link.close()
            raise
        self.log.info(
            f"{self._serial_number} (firmware {self._firmware}): {self._wavelength:g} nm, "
            f"Pmax {self._pmax_mw:g} mW, limit {self._max_power_mw:g} mW"
        )

    def _initialize(self, wavelength: float | None, max_power_mw: float | None) -> None:
        link = self._link
        self._serial_number = link.exchange("id").lines[-1].removeprefix("SN:").strip()
        self._firmware = link.exchange("ver").single()
        satellite = link.exchange("sh sat").fields()
        try:
            self._pmax_mw = float(satellite["Pmax"].split()[0])
            self._channels = int(satellite["channels"])
        except (KeyError, ValueError, IndexError):
            raise IBeamError("sh sat", f"no Pmax / channels in {satellite!r}") from None
        if self._power_channel not in range(1, self._channels + 1):
            raise ValueError(f"power_channel must be 1 to {self._channels}, got {self._power_channel!r}")
        self._max_power_mw = min(self._pmax_mw, max_power_mw or self._pmax_mw)
        self._wavelength = self._resolve_wavelength(wavelength)
        self.off()
        self._write_control_mode("software")
        if self._link.levels()[self._power_channel] > self._max_power_mw:
            self._set_channel_power(self._power_channel, self._max_power_mw)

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
        self._link.exchange(on_command if on else off_command)
        if self._link.state(query) != on:
            raise IBeamError(on_command if on else off_command, f"{query} does not read {'ON' if on else 'OFF'}")

    # ---- laser contract --------------------------------------------------------------------
    @property
    def wavelength(self) -> float:
        """From the serial number (``...-405HP...``), or as configured."""
        return self._wavelength

    @property
    def power(self) -> float:
        """The power channel's setpoint."""
        self._ensure_open()
        return self._link.levels()[self._power_channel]

    @property
    def power_range(self) -> Span:
        return Span(0.0, self._max_power_mw)

    @property
    def is_on(self) -> bool:
        return not self._closed and self._link.state("sta la")

    @property
    def control_mode(self) -> ControlMode:
        self._ensure_open()
        return "digital" if self._link.state("sta ext") else "software"

    @property
    def pins(self) -> list[Pin]:
        return [Pin(name="ttl_in", direction="in", kind="digital")]

    def on(self) -> None:
        """Switch the diode on (it ramps up, 'laser on: slow') and wait ``startup_delay_s``."""
        self._ensure_open()
        try:
            with self._link.t.transaction():
                if not self.is_on:
                    self._switch("la on", "la off", "sta la", True)
                    self._enabled_at = monotonic()
            self._wait_for_startup()
        except Exception as error:
            try:
                self.off()
            except Exception as cleanup_error:
                raise ExceptionGroup("iBeam enable and switch-off failed", [error, cleanup_error]) from None
            raise

    def _wait_for_startup(self) -> None:
        start = self._enabled_at if self._enabled_at is not None else monotonic()
        deadline = min(start + self._startup_delay_s, monotonic() + _STARTUP_TIMEOUT_S)
        while (remaining := deadline - monotonic()) > 0:
            sleep(min(remaining, _POLL_S))
        if not self.is_on:
            raise IBeamError("sta la", "the laser switched off during startup")

    def off(self) -> None:
        if self._closed:
            return
        self._switch("la on", "la off", "sta la", False)
        self._enabled_at = None

    def _set_power(self, value: float) -> None:
        self._ensure_open()
        self._set_channel_power(self._power_channel, value)

    def _set_channel_power(self, channel: int, value: float) -> None:
        if not isfinite(value) or not 0 <= value <= self._max_power_mw:
            raise ValueError(f"channel power must be in 0..{self._max_power_mw} mW, got {value}")
        command = f"ch {channel} pow {value:.3f}"
        with self._link.t.transaction():
            self._link.exchange(command)
            readback = self._link.levels()[channel]
        if abs(readback - value) > self._tolerance_mw:
            raise IBeamError(command, f"channel {channel} reads {readback} mW after setting {value} mW")

    def _set_control_mode(self, mode: ControlMode) -> None:
        self._ensure_open()
        if mode not in ("software", "digital"):
            raise ValueError(f"{self.id} does not do {mode} control")
        with self._link.t.transaction():
            if self.control_mode == mode:
                return
            was_on = self.is_on
            if was_on:
                self.off()
            self._write_control_mode(mode)
        if was_on:
            self.on()

    def _write_control_mode(self, mode: ControlMode) -> None:
        self._switch("en ext", "di ext", "sta ext", mode == "digital")

    # ---- readings --------------------------------------------------------------------------
    @property
    @stream("fast", label="Measured Power", units="mW")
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
        return self._link.levels()[1]

    @channel_1_power_mw.setter
    def channel_1_power_mw(self, value: float) -> None:
        self._ensure_open()
        self._set_channel_power(1, value)

    @number(minimum=0.0, maximum=lambda self: self._max_power_mw, step=0.001)
    @stream(label="Channel 2 Power", units="mW")
    def channel_2_power_mw(self) -> float:
        self._ensure_open()
        return self._link.levels()[2]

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
        value = self._link.exchange("sh sat").fields().get(f"fine {which}", "")
        try:
            return float(value.split()[0])
        except (ValueError, IndexError):
            raise IBeamError("sh sat", f"no fine {which} value, got {value!r}") from None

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
        limits: dict[str, float] = {}
        for line in self._link.exchange("sh limit").lines:
            name, _, value = line.partition(":")
            limits[name.strip()] = float(value.split()[0])
        return limits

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
        """Switch the laser off and release the port; a failed switch-off leaves it open for a retry."""
        if self._closed:
            return
        self.off()
        self._link.close()
        self._closed = True
