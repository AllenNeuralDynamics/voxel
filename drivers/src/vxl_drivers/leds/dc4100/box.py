"""Serial protocol of the Thorlabs DC4100 / DC4104 four-channel LED driver (the TigerBox of this package).

The unit enumerates as an FTDI virtual COM port (Thorlabs VID 0x1313, PID 0x8066) and speaks newline-terminated
ASCII at 115200 baud. Thorlabs' VISA driver, ``TLDC4100_64.dll``, is a thin wrapper around these commands; this
module sends them directly, so no Thorlabs software or NI-VISA is needed. The command set below comes from the
DLL's format strings and was checked on a DC4104 (firmware 1.4.0)::

    CC ch mA  / CC? ch    constant-current setpoint, whole mA          (constant-current mode)
    L ch mA   / L? ch     user current limit; also 100 % in brightness mode
    ML ch mA  / ML? ch    maximum current limit (the LED's rating); volatile, reset at power-up
    BP ch %   / BP? ch    brightness in % of the user limit; writable only in brightness mode
    O ch 0|1  / O? ch     LED output off / on; ch -1 switches every channel
    M mode    / M?        operation mode for all channels: 0 constant current, 1 brightness, 2 external
    SM 0|1    / SM?       selection mode: 0 several channels on at once, 1 one at a time
    B %       / B?        display brightness
    R?                    status register (bits below)
    WL? / FB? / HN? / HS? / T? ch    LED head wavelength, forward bias, name, serial number, type
    H? / N? / S? / V?     manufacturer / model / serial number / firmware
    E?                    error queue: "ERROR <code>:<text>", code 0 when there is none

``ch`` is 0-based on the wire; this module takes front-panel channels 1 to 4 and converts. Set commands send no
reply, even when refused: a refused value leaves the old one in place and only ``E?`` reports it, so every
:meth:`DC4100.command` is followed by ``E?``. An unknown command is answered at once with an ``ERROR 11`` line.
"""

import logging
import re
from dataclasses import dataclass
from enum import IntEnum
from typing import Self

from serial import Serial, SerialException
from serial.tools import list_ports

from vxl_drivers.serial import SerialTransport

log = logging.getLogger("dc4100")

BAUD = 115200
CHANNELS = (1, 2, 3, 4)
USB_VID = 0x1313  # Thorlabs; the DC4100 family's FTDI bridge reports PID 0x8066
MAX_CURRENT_MA = 1000  # per channel (DC4104 specification and the DLL's 0..1 A ranges)
REPLY_TIMEOUT_S = 0.5
_ERROR = re.compile(r"ERROR\s*(-?\d+)\s*:\s*(.*)")
_PORT_NAME = re.compile(r"(?i)^(COM\d+|/dev/.+)$")
# After an error reply, how long to wait for a second line: an unknown command answers at once, then E? answers.
_ERROR_TAIL_S = 0.05


class OperationMode(IntEnum):
    CONSTANT_CURRENT = 0
    BRIGHTNESS = 1
    EXTERNAL = 2


class SelectionMode(IntEnum):
    MULTI = 0  # several channels can be on at once
    SINGLE = 1  # switching a channel on switches the others off (measured)


class HeadType(IntEnum):
    """LED head type reported by ``T?`` (TLDC4100.h)."""

    NO_HEAD = 0
    FOUR_CHANNEL = 1
    ONE_CHANNEL = 2
    NOT_SUPPORTED = 253
    UNKNOWN = 254
    NO_EEPROM = 255  # a head without identification memory: no name, serial, wavelength or forward bias


class Error(IntEnum):
    """Error codes seen on the DC4104 (``E?`` and immediate replies)."""

    NONE = 0
    OUT_OF_RANGE = 3
    WRONG_MODE = 9
    UNKNOWN_COMMAND = 11
    INVALID_PARAMETER = 13
    INVALID_CHANNEL = 25
    CLIPPED_TO_LIMIT = 37


class DC4100Error(ConnectionError):
    """A command the unit refused, or a missing or malformed reply."""

    def __init__(self, command: str, message: str, code: int | None = None) -> None:
        self.command = command
        self.code = code
        self.message = message
        prefix = f"error {code}: " if code is not None else ""
        super().__init__(f"DC4100 {command!r}: {prefix}{message}")


@dataclass(frozen=True)
class Identity:
    manufacturer: str
    model: str
    serial_number: str
    firmware: str


@dataclass(frozen=True)
class Status:
    """The status register (``R?``); bit layout from TLDC4100.h. Each condition has a 'changed' bit below it."""

    register: int

    SUPPLY_FAULT = 0x2  # STAT_VCC_FAIL
    OVER_TEMPERATURE = 0x8  # STAT_OTP
    _NO_LED = 0x20  # STAT_NO_LED1, channel n at << 2 * (n - 1)
    _LED_OPEN = 0x2000  # STAT_LED_OPEN1
    _LED_LIMIT = 0x200000  # STAT_LED_LIMIT1

    @property
    def supply_fault(self) -> bool:
        return bool(self.register & self.SUPPLY_FAULT)

    @property
    def over_temperature(self) -> bool:
        return bool(self.register & self.OVER_TEMPERATURE)

    def no_led(self, channel: int) -> bool:
        return bool(self.register & (self._NO_LED << 2 * _index(channel)))

    def led_open(self, channel: int) -> bool:
        return bool(self.register & (self._LED_OPEN << 2 * _index(channel)))

    def limit_reached(self, channel: int) -> bool:
        return bool(self.register & (self._LED_LIMIT << 2 * _index(channel)))

    def unit_faults(self) -> list[str]:
        unit = (("supply fault", self.supply_fault), ("over temperature", self.over_temperature))
        return [name for name, on in unit if on]

    def channel_faults(self, channel: int) -> list[str]:
        tests = (("no LED", self.no_led), ("LED open", self.led_open), ("limit", self.limit_reached))
        return [f"{name} (channel {channel})" for name, test in tests if test(channel)]


def _index(channel: int) -> int:
    """Front-panel channel (1-4) to the 0-based wire index."""
    if isinstance(channel, bool) or not isinstance(channel, int) or channel not in CHANNELS:
        raise ValueError(f"DC4100 channel must be 1 to 4, got {channel!r}")
    return channel - 1


def list_units() -> list[tuple[str, str, str]]:
    """Serial ports with Thorlabs' USB vendor ID: ``(port, usb_serial_number, description)``."""
    return [(p.device, p.serial_number or "", p.description) for p in list_ports.comports() if p.vid == USB_VID]


def resolve_port(spec: str) -> str:
    """Return the serial port for ``spec``: a port name (``COM13``, ``/dev/ttyUSB0``), the unit's serial number
    (``M00959046``, from its label or ``S?``) or its USB serial number (``TL8CB9I1``; Windows adds an ``A``)."""
    if _PORT_NAME.match(spec):
        return spec
    ports = [p for p in list_ports.comports() if p.vid == USB_VID]
    for p in ports:
        usb = (p.serial_number or "").upper()
        if usb and usb.rstrip("A") == spec.upper().rstrip("A"):
            return p.device
    for p in ports:  # the label serial number is only known to the unit itself
        try:
            with DC4100(p.device) as unit:
                if unit.identity.serial_number == spec:
                    return p.device
        except (DC4100Error, SerialException, OSError):
            continue  # busy or not a DC4100
    found = ", ".join(f"{p.device} (usb {p.serial_number})" for p in ports) or "none"
    raise ValueError(f"No DC4100 with serial number {spec!r}; Thorlabs ports: {found}")


class DC4100:
    """One DC4100 / DC4104 unit on a serial port. Thread-safe: every exchange holds the transport's lock."""

    def __init__(self, port: str, *, timeout_s: float = REPLY_TIMEOUT_S) -> None:
        self.port = port
        self.t = SerialTransport(port, baud=BAUD, timeout=timeout_s)
        try:
            self.t.ser.write_timeout = timeout_s
            self.t.write(b"\n")  # end any partial command a previous session left in the unit's input buffer
            self.t.drain_input(quiet_s=0.1)
            self.identity = self._identify()
        except Exception:
            self.t.close()
            raise
        i = self.identity
        log.info("Opened %s %s (firmware %s) on %s", i.model, i.serial_number, i.firmware, port)

    def _identify(self) -> Identity:
        identity = Identity(self.query("H?"), self.query("N?"), self.query("S?"), self.query("V?"))
        if not identity.model.upper().startswith("DC41"):
            raise DC4100Error("N?", f"{self.port} is a {identity.model!r}, not a DC4100")
        return identity

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.t.close()

    # ---- exchanges -----------------------------------------------------------------------
    def query(self, command: str) -> str:
        """Send a query and return its reply line."""
        with self.t.transaction() as port:
            self.t.drain_input()
            reply = self._send(port, command, f"{command}\n")
            if (m := _ERROR.fullmatch(reply)) is not None:
                raise DC4100Error(command, m[2].strip(), int(m[1]))
        return reply

    def command(self, command: str) -> None:
        """Send a set command and confirm it with ``E?``; raise :class:`DC4100Error` if the unit refused it."""
        with self.t.transaction() as port:
            self.t.drain_input()
            reply = self._send(port, command, f"{command}\nE?\n")
            m = _ERROR.fullmatch(reply)
            if m is None:
                raise DC4100Error(command, f"unexpected reply {reply!r}")
            if (code := int(m[1])) != Error.NONE:
                self.t.drain_input(quiet_s=_ERROR_TAIL_S)  # the E? reply that follows an immediate error
                raise DC4100Error(command, m[2].strip(), code)

    def _send(self, port: Serial, command: str, payload: str) -> str:
        try:
            port.write(payload.encode("ascii"))
            raw = port.readline()
        except SerialException as e:
            raise DC4100Error(command, f"serial error: {e}") from e
        if not raw.endswith(b"\n"):
            raise DC4100Error(command, f"no reply on {self.port}")
        return raw.decode("ascii", errors="replace").strip()

    def number(self, command: str) -> float:
        reply = self.query(command)
        try:
            return float(reply)
        except ValueError:
            raise DC4100Error(command, f"expected a number, got {reply!r}") from None

    def integer(self, command: str) -> int:
        value = self.number(command)
        if value != int(value):
            raise DC4100Error(command, f"expected an integer, got {value}")
        return int(value)

    # ---- unit ----------------------------------------------------------------------------
    def mode(self) -> OperationMode:
        return OperationMode(self.integer("M?"))

    def set_mode(self, mode: OperationMode) -> None:
        self.command(f"M {OperationMode(mode).value}")

    def selection_mode(self) -> SelectionMode:
        return SelectionMode(self.integer("SM?"))

    def set_selection_mode(self, mode: SelectionMode) -> None:
        """Switches every output off, even when the mode does not change (measured)."""
        self.command(f"SM {SelectionMode(mode).value}")

    def display_brightness(self) -> int:
        return self.integer("B?")

    def set_display_brightness(self, percent: int) -> None:
        self.command(f"B {int(percent)}")

    def status(self) -> Status:
        return Status(self.integer("R?"))

    # ---- channels (1-4) ------------------------------------------------------------------
    def output(self, channel: int) -> bool:
        return self.integer(f"O? {_index(channel)}") != 0

    def set_output(self, channel: int | None, on: bool) -> None:
        """Switch one channel, or every channel when ``channel`` is None."""
        index = -1 if channel is None else _index(channel)
        self.command(f"O {index} {int(bool(on))}")

    def current_ma(self, channel: int) -> int:
        return self.integer(f"CC? {_index(channel)}")

    def set_current_ma(self, channel: int, milliamps: int) -> None:
        """Whole mA only: the unit refuses fractions (INVALID_PARAMETER) and values above the user limit."""
        self.command(f"CC {_index(channel)} {int(milliamps)}")

    def limit_ma(self, channel: int) -> int:
        return self.integer(f"L? {_index(channel)}")

    def set_limit_ma(self, channel: int, milliamps: int) -> None:
        """Lowering the limit below the current setpoint clips the setpoint to it. A limit above the maximum limit
        is clipped to it (CLIPPED_TO_LIMIT); above 1000 mA it is refused (OUT_OF_RANGE). Measured."""
        self.command(f"L {_index(channel)} {int(milliamps)}")

    def max_limit_ma(self, channel: int) -> int:
        return self.integer(f"ML? {_index(channel)}")

    def set_max_limit_ma(self, channel: int, milliamps: int) -> None:
        self.command(f"ML {_index(channel)} {int(milliamps)}")

    def brightness_percent(self, channel: int) -> float:
        return self.number(f"BP? {_index(channel)}")

    def set_brightness_percent(self, channel: int, percent: float) -> None:
        """Refused (WRONG_MODE) unless the unit is in brightness mode."""
        self.command(f"BP {_index(channel)} {float(percent):.8e}")

    def wavelength_nm(self, channel: int) -> float:
        """0 when the head stores no wavelength."""
        return self.number(f"WL? {_index(channel)}")

    def forward_bias_v(self, channel: int) -> float:
        """0 when the head stores no forward bias."""
        return self.number(f"FB? {_index(channel)}")

    def head_name(self, channel: int) -> str:
        return self.query(f"HN? {_index(channel)}")

    def head_serial_number(self, channel: int) -> str:
        return self.query(f"HS? {_index(channel)}")

    def head_type(self, channel: int) -> HeadType | int:
        value = self.integer(f"T? {_index(channel)}")
        try:
            return HeadType(value)
        except ValueError:
            return value

    def snapshot(self) -> dict:
        """Every readable setting, for logging or for restoring a unit after a test."""
        state: dict = {"M": self.mode(), "SM": self.selection_mode(), "B": self.display_brightness()}
        for ch in CHANNELS:
            state[ch] = {
                "O": self.output(ch),
                "CC": self.current_ma(ch),
                "L": self.limit_ma(ch),
                "ML": self.max_limit_ma(ch),
                "BP": self.brightness_percent(ch),
            }
        return state

    def restore(self, state: dict) -> None:
        """Put back a :meth:`snapshot`: every channel off first, then limits, setpoints and modes."""
        self.set_output(None, False)
        self.set_mode(OperationMode.CONSTANT_CURRENT)
        for ch in CHANNELS:
            self.set_max_limit_ma(ch, state[ch]["ML"])
            self.set_limit_ma(ch, state[ch]["L"])
            self.set_current_ma(ch, state[ch]["CC"])
        self.set_mode(OperationMode.BRIGHTNESS)  # BP is writable only in brightness mode
        for ch in CHANNELS:
            self.set_brightness_percent(ch, state[ch]["BP"])
        self.set_mode(state["M"])
        self.set_selection_mode(state["SM"])
        self.set_display_brightness(state["B"])
        for ch in CHANNELS:
            if state[ch]["O"]:
                self.set_output(ch, True)
