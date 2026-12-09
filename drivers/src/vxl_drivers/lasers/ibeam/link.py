"""Prompt-framed serial protocol for the TOPTICA iBeam smart."""

import re
from math import isfinite

from vxl_drivers.serial import SerialTransport

BAUD = 115200
PROMPT = b"CMD> "
_SYS = re.compile(r"%SYS-([IWEF])-(\d{3}),?\s*(.*)")
_LEVEL = re.compile(r"CH(\d+),\s*PWR:\s*(.+)")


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

    def quantity(self, text: str, unit: str) -> float:
        """Read a device value with its unit, converting µW to mW for power readings."""
        try:
            numeric, reported_unit = text.split()
            value = float(numeric)
        except ValueError:
            raise IBeamError(self.command, f"expected a value in {unit}, got {text!r}") from None
        if not isfinite(value):
            raise IBeamError(self.command, f"non-finite value in {text!r}")
        if reported_unit == "uW" and unit == "mW":
            return value / 1000.0
        if reported_unit != unit:
            raise IBeamError(self.command, f"reply in {reported_unit}, expected {unit}")
        return value


class IBeamSmartLink:
    """Open the serial port and set up prompt-framed command replies."""

    def __init__(self, port: str, *, timeout_s: float = 2.0) -> None:
        if not isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be finite and positive")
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
            try:
                self.t.drain_input()
                port.write(f"{command}\r\n".encode("ascii"))
                raw = port.read_until(PROMPT, size=65536)
            except OSError as e:
                raise IBeamError(command, f"serial error: {e}") from e
        if not raw.endswith(PROMPT):
            raise IBeamError(command, f"no prompt from {self.port}; check the port and that TOPAS is closed")
        return Reply(command, raw[: -len(PROMPT)].decode("ascii", errors="replace"))

    def serial_number(self) -> str:
        serial_number = self.exchange("id").fields().get("SN", "")
        if not serial_number.upper().startswith("IBEAM-SMART-"):
            raise IBeamError("id", f"expected an iBeam smart serial number, got {serial_number!r}")
        return serial_number

    def state(self, command: str) -> bool:
        """``sta ...`` queries: ON / OFF."""
        value = self.exchange(command).single().upper()
        if value not in ("ON", "OFF"):
            raise IBeamError(command, f"expected ON or OFF, got {value!r}")
        return value == "ON"

    def measurement(self, command: str, unit: str) -> float:
        """``sh pow`` / ``sh cur`` / ``sh temp``: ``NAME = value unit``, returned in ``unit``."""
        reply = self.exchange(command)
        _, _, value = reply.single().partition("=")
        return reply.quantity(value, unit)

    def levels(self) -> dict[int, float]:
        """Channel power setpoints in mW (``sh level pow``)."""
        reply = self.exchange("sh level pow")
        levels: dict[int, float] = {}
        for line in reply.lines:
            match = _LEVEL.fullmatch(line)
            if match is None:
                raise IBeamError(reply.command, f"invalid channel power: {line!r}")
            channel = int(match[1])
            power = reply.quantity(match[2], "mW")
            if channel in levels or channel < 1 or power < 0:
                raise IBeamError(reply.command, f"invalid channel power: {line!r}")
            levels[channel] = power
        if not levels:
            raise IBeamError("sh level pow", f"no channel levels in {reply.text!r}")
        return levels

    def channel_power(self, channel: int) -> float:
        levels = self.levels()
        if channel not in levels:
            raise IBeamError("sh level pow", f"missing power readback for channel {channel}")
        return levels[channel]

    def close(self) -> None:
        self.t.close()
