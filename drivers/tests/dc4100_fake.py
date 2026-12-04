"""A fake Thorlabs DC4104 behind a fake pyserial port, modelled on the unit (firmware 1.4.0) as measured.

What it reproduces: newline-terminated ASCII replies ending in CRLF; set commands that reply nothing, with refusals
only reported by ``E?`` (which then clears the error); unknown commands answered at once with ``ERROR 11``; integer
mA for CC / L / ML; a setpoint above the user limit, or a limit above the maximum limit, clipped to it (error 37);
values above 1000 mA refused (error 3); lowering a limit clipping what it caps; BP writable only in brightness mode
(error 9); single selection mode switching the other channels off; any selection-mode write switching every output
off; ``O -1`` for every channel; heads without memory (type 255, "n/a", wavelength 0). Partial lines wait in the
unit's input buffer until their newline arrives.
"""

import re
import threading
from dataclasses import dataclass, field

ERRORS = {
    0: "No Error.",
    3: "Out of range.",
    9: "Wrong operation mode.",
    11: "Unknown command.",
    13: "Invalid parameter.",
    25: "Invalid channel.",
    37: "Input LED {n} was clipped to limit.",
}


@dataclass
class Channel:
    o: int = 0
    cc: int = 10
    l: int = 1000  # noqa: E741 - the protocol's name
    ml: int = 1000
    bp: float = 1.0
    wl: float = 0.0
    fb: float = 0.0
    hn: str = "n/a"
    hs: str = "n/a"
    t: int = 255


@dataclass
class FakeDC4100:
    """The unit's state and command interpreter."""

    model: str = "DC4104"
    serial_number: str = "M00959046"
    m: int = 0
    sm: int = 1
    b: int = 100
    status_extra: int = 0  # extra status-register bits a test sets (faults)
    channels: list[Channel] = field(default_factory=lambda: [Channel() for _ in range(4)])
    error: int = 0
    error_channel: int = 0
    log: list[str] = field(default_factory=list)
    silent: bool = False  # stop answering (unplugged)
    refuse_output: bool = False  # O ch 1 accepted but the LED stays off

    def ch(self, n: int) -> Channel:
        return self.channels[n]

    def _fail(self, code: int, channel: int = 0) -> None:
        self.error, self.error_channel = code, channel

    def handle(self, line: str) -> str | None:
        """Run one command line; return the reply line (without CRLF) or None."""
        self.log.append(line)
        if self.silent:
            return None
        parts = line.split()
        if not parts:
            return None
        cmd, args = parts[0], parts[1:]
        try:
            return self._dispatch(cmd, args)
        except _UnknownCommandError:
            return "ERROR 11:Unknown command."

    def _dispatch(self, cmd: str, args: list[str]) -> str | None:
        unit_queries = {
            "H?": "Thorlabs GmbH",
            "N?": self.model,
            "S?": self.serial_number,
            "V?": "1.4.0",
            "M?": str(self.m),
            "SM?": str(self.sm),
            "B?": str(self.b),
            "R?": str(self.status_register()),
        }
        if cmd in unit_queries and not args:
            return unit_queries[cmd]
        if cmd == "E?":
            code, n = self.error, self.error_channel
            self.error = 0
            return f"ERROR {code}:{ERRORS[code].format(n=n + 1)}"
        channel_queries = {
            "O?": lambda c: str(c.o),
            "CC?": lambda c: str(c.cc),
            "L?": lambda c: str(c.l),
            "ML?": lambda c: str(c.ml),
            "BP?": lambda c: f"{c.bp:.8e}",
            "WL?": lambda c: f"{c.wl:f}",
            "FB?": lambda c: f"{c.fb:f}",
            "HN?": lambda c: c.hn,
            "HS?": lambda c: c.hs,
            "T?": lambda c: str(c.t),
        }
        if cmd in channel_queries:
            if len(args) != 1:
                raise _UnknownCommandError
            index = _int(args[0])
            if index is None or not 0 <= index < 4:
                return "ERROR 25:Invalid channel."
            return channel_queries[cmd](self.ch(index))
        if cmd in ("M", "SM", "B") and len(args) == 1:
            value = _int(args[0])
            limits = {"M": 2, "SM": 1, "B": 100}
            if value is None:
                self._fail(13)
            elif not 0 <= value <= limits[cmd]:
                self._fail(3)
            else:
                setattr(self, cmd.lower(), value)
                if cmd == "SM":  # any selection-mode write switches every output off
                    for c in self.channels:
                        c.o = 0
            return None
        if cmd in ("O", "CC", "L", "ML", "BP") and len(args) == 2:
            index = _int(args[0])
            if index is None or not (-1 if cmd == "O" else 0) <= index < 4:
                self._fail(25)
                return None
            if cmd == "BP":
                self._set_bp(index, args[1])
                return None
            value = _int(args[1])
            if value is None:
                self._fail(13)
                return None
            getattr(self, f"_set_{cmd.lower()}")(index, value)
            return None
        raise _UnknownCommandError

    def _set_o(self, index: int, value: int) -> None:
        if value not in (0, 1):
            self._fail(3)
            return
        targets = range(4) if index == -1 else [index]
        if value and self.sm == 1 and index != -1:
            for c in self.channels:
                c.o = 0
        for i in targets:
            self.ch(i).o = 0 if self.refuse_output else value

    def _set_cc(self, index: int, value: int) -> None:
        c = self.ch(index)
        if value < 0:
            self._fail(3)
        elif value > c.l:
            c.cc = c.l
            self._fail(37, index)
        else:
            c.cc = value

    def _set_l(self, index: int, value: int) -> None:
        c = self.ch(index)
        if not 0 <= value <= 1000:
            self._fail(3)
            return
        if value > c.ml:
            value = c.ml
            self._fail(37, index)
        c.l = value
        c.cc = min(c.cc, value)

    def _set_ml(self, index: int, value: int) -> None:
        c = self.ch(index)
        if not 0 <= value <= 1000:
            self._fail(3)
            return
        c.ml = value
        c.l = min(c.l, value)
        c.cc = min(c.cc, c.l)

    def _set_bp(self, index: int, text: str) -> None:
        try:
            value = float(text)
        except ValueError:
            self._fail(13)
            return
        if self.m != 1:
            self._fail(9)
        elif not 0 <= value <= 100:
            self._fail(3)
        else:
            self.ch(index).bp = value

    def status_register(self) -> int:
        return self.status_extra


class _UnknownCommandError(Exception):
    pass


def _int(text: str) -> int | None:
    return int(text) if re.fullmatch(r"-?\d+", text) else None


class FakeSerial:
    """The parts of ``serial.Serial`` that SerialTransport and the driver use; reads never block."""

    def __init__(self, unit: FakeDC4100, port: str, baudrate: int, timeout: float) -> None:
        self.unit = unit
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.write_timeout: float | None = None
        self.is_open = True
        self._in = b""  # bytes the unit has not seen a newline for yet
        self._out = bytearray()  # the unit's replies, waiting to be read
        self._lock = threading.Lock()

    def write(self, data: bytes) -> int:
        with self._lock:
            self._in += data
            *lines, self._in = self._in.split(b"\n")
            for raw in lines:
                reply = self.unit.handle(raw.decode("ascii").strip())
                if reply is not None:
                    self._out += reply.encode("ascii") + b"\r\n"
        return len(data)

    def flush(self) -> None:
        pass

    @property
    def in_waiting(self) -> int:
        return len(self._out)

    def read(self, size: int = 1) -> bytes:
        with self._lock:
            chunk = bytes(self._out[:size])
            del self._out[:size]
        return chunk

    def readline(self) -> bytes:
        with self._lock:
            end = self._out.find(b"\n")
            n = len(self._out) if end < 0 else end + 1
            line = bytes(self._out[:n])
            del self._out[:n]
        return line

    def inject(self, data: bytes) -> None:
        """Bytes that arrive unasked (a reply left over from a previous session)."""
        with self._lock:
            self._out += data

    def reset_input_buffer(self) -> None:
        with self._lock:
            self._out.clear()

    def close(self) -> None:
        self.is_open = False


@dataclass
class FakePortInfo:
    """A ``serial.tools.list_ports`` entry."""

    device: str
    serial_number: str | None
    description: str
    vid: int | None = 0x1313


class FakeBus:
    """Every fake unit by port name; ``open`` stands in for ``serial.Serial``."""

    def __init__(self) -> None:
        self.units: dict[str, FakeDC4100] = {}
        self.usb_serials: dict[str, str] = {}
        self.ports: dict[str, FakeSerial] = {}
        self.busy: set[str] = set()
        self.opened: list[str] = []
        self.leftover: dict[str, bytes] = {}  # bytes waiting on a port when it opens

    def add(self, port: str, unit: FakeDC4100, usb_serial: str = "TL8CB9I1A") -> FakeDC4100:
        self.units[port] = unit
        self.usb_serials[port] = usb_serial
        return unit

    def open(self, port: str, baudrate: int = 9600, timeout: float | None = None, **_kw: object) -> FakeSerial:
        if port in self.busy or (port in self.ports and self.ports[port].is_open):
            raise OSError(f"could not open port {port}: access denied")
        if port not in self.units:
            raise OSError(f"could not open port {port}: not found")
        self.opened.append(port)
        self.ports[port] = FakeSerial(self.units[port], port, baudrate, timeout or 0.0)
        self.ports[port].inject(self.leftover.pop(port, b""))
        return self.ports[port]

    def comports(self) -> list[FakePortInfo]:
        infos = [
            FakePortInfo(port, self.usb_serials[port], f"{unit.model} - 4 Channel LED Driver ({port})")
            for port, unit in self.units.items()
        ]
        return [FakePortInfo("COM1", None, "Communications Port (COM1)", vid=None), *infos]
