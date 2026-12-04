"""A fake TOPTICA iBeam smart behind a fake pyserial port, modelled on an iBEAM-SMART-CD-405HP4X (firmware
iBPs-001A01-05) as read on hardware: replies framed ``\\r\\n<lines>\\r\\nCMD> ``, ``%SYS-W-027, command unknown``,
``%SYS-E-103, channel limit``, ``%SYS-I-077, scaled`` information lines before measurements, ON/OFF states, and the
``sh sat`` / ``sh level pow`` / ``sh limit`` / ``sh timer`` layouts. Echo and prompt can be switched off.
"""

import threading
from dataclasses import dataclass, field


@dataclass
class FakeIBeam:
    serial_number: str = "iBEAM-SMART-CD-405HP4X-18328"
    pmax_mw: float = 400.0
    channels: int = 2
    laser_on: bool = True
    enabled: dict[int, bool] = field(default_factory=lambda: {1: True, 2: True})
    levels: dict[int, float] = field(default_factory=lambda: {1: 0.0, 2: 2.0})
    ext: bool = False
    fine: bool = True
    fine_a: int = 255  # stored in 1/255 steps
    fine_b: int = 25
    clip: str = "PASS"
    temp_check: str = "PASS"
    supply: str = "GOOD"
    echo: bool = False
    prompt: bool = True
    refuse_laser_on: bool = False  # la on accepted, but the laser stays off (e.g. interlock)
    log: list[str] = field(default_factory=list)
    port: "FakeIBeamSerial | None" = None  # the last opened port

    def handle(self, line: str) -> list[str]:
        """Reply lines for one command (without framing)."""
        self.log.append(line)
        words = line.split()
        on_off = {True: "ON", False: "OFF"}
        if not words:
            return []
        match words:
            case ["id"] | ["serial"] | ["sh", "serial"]:
                return ["READ:INF", f"SN: {self.serial_number}"]
            case ["ver"]:
                return ["iBPs-001A01-05"]
            case ["echo", "on" | "off" as v]:
                self.echo = v == "on"
                return []
            case ["prom", "on" | "off" as v]:
                self.prompt = v == "on"
                return []
            case ["la", "on" | "off" as v]:
                self.laser_on = v == "on" and not self.refuse_laser_on
                return []
            case ["sta", "la"]:
                return [on_off[self.laser_on]]
            case ["en" | "di" as verb, "ext"]:
                self.ext = verb == "en"
                return []
            case ["sta", "ext"]:
                return [on_off[self.ext]]
            case ["en" | "di" as verb, n] if n.isdigit():
                if int(n) not in self.enabled:
                    return ["%SYS-E-103, channel limit"]
                self.enabled[int(n)] = verb == "en"
                return []
            case ["sta", "ch", n] if n.isdigit():
                return [on_off[self.enabled.get(int(n), False)]]
            case ["ch", n, "pow", p] if n.isdigit():
                if int(n) not in self.levels:
                    return ["%SYS-E-103, channel limit"]
                self.levels[int(n)] = round(float(p), 3)
                return []
            case ["sh", "level", "pow"]:
                return [f"CH{ch}, PWR: {p:6.3f} mW" for ch, p in self.levels.items()]
            case ["fine", "on" | "off" as v]:
                self.fine = v == "on"
                return []
            case ["sta", "fine"]:
                return [on_off[self.fine]]
            case ["fine", "a" | "b" as which, p]:
                setattr(self, f"fine_{which}", round(float(p) / 100 * 255))
                return []
            case ["sh", "sat"]:
                return [
                    "version: 502A002Axx-3-Axx",
                    f"channels:     {self.channels}",
                    f"Pmax:   {self.pmax_mw:g} mW",
                    "Imax: 263.0 mA",
                    f"fine a: {self.fine_a:04X}h = {self.fine_a:05d}d -> {self.fine_a / 255 * 100:05.1f} %",
                    f"fine b: {self.fine_b:04X}h = {self.fine_b:05d}d -> {self.fine_b / 255 * 100:05.1f} %",
                ]
            case ["sh", "pow"]:
                p = sum(self.levels[ch] for ch in self.levels if self.enabled[ch]) if self.laser_on else 0.0
                return ["%SYS-I-077, scaled", f"PIC  = {round(p * 1000):06d} uW  "]
            case ["sh", "cur"]:
                return ["%SYS-I-077, scaled", f"LDC  = {33.0 if self.laser_on else 0.0:05.1f} mA  "]
            case ["sh", "temp"]:
                return ["%SYS-I-077, scaled", "TEMP = 025.0  C  "]
            case ["sh", "limit"]:
                return ["WARN:263.0 mA", "SOFT:263.0 mA", "CLIP:265.0 mA", "POTI:275.0 mA"]
            case ["sh", "timer"]:
                return ["PowerUP: 00006104 s", "LaserUP: 00004838 s"]
            case ["sta", "clip"]:
                return [self.clip]
            case ["sta", "temp"]:
                return [self.temp_check]
            case ["sta", "supp"]:
                return [self.supply]
            case ["reset", "clip"]:
                self.clip = "PASS"
                return []
            case _:
                return ["%SYS-W-027, command unknown"]


class FakeIBeamSerial:
    """The parts of ``serial.Serial`` SerialTransport and the driver use; reads never block."""

    def __init__(self, laser: FakeIBeam, port: str) -> None:
        self.laser = laser
        self.port = port
        self.baudrate = 115200
        self.timeout = 2.0
        self.write_timeout: float | None = None
        self.is_open = True
        self._in = b""
        self._out = bytearray()
        self._lock = threading.Lock()

    def write(self, data: bytes) -> int:
        with self._lock:
            self._in += data
            *lines, self._in = self._in.split(b"\r\n")
            for raw in lines:
                text = raw.decode("ascii")
                reply = self.laser.handle(text.strip())
                out = (text + "\r\n" if self.laser.echo else "") + "\r\n"
                out += "".join(f"{line}\r\n" for line in reply)
                out += "CMD> " if self.laser.prompt else ""
                self._out += out.encode("ascii")
        return len(data)

    @property
    def in_waiting(self) -> int:
        return len(self._out)

    def read(self, size: int = 1) -> bytes:
        with self._lock:
            chunk = bytes(self._out[:size])
            del self._out[:size]
        return chunk

    def read_until(self, expected: bytes = b"\n", size: int | None = None) -> bytes:
        with self._lock:
            end = self._out.find(expected)
            n = len(self._out) if end < 0 else end + len(expected)
            if size is not None:
                n = min(n, size)
            chunk = bytes(self._out[:n])
            del self._out[:n]
        return chunk

    def reset_input_buffer(self) -> None:
        with self._lock:
            self._out.clear()

    def close(self) -> None:
        self.is_open = False
