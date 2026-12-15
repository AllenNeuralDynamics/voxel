"""The Oxxius L4cc/L6cc combiner: its serial port, its populated slots, and which device has each.

A slot is addressed by its prefix, ``L1`` to ``L6``: ``L5 ?SP`` asks the laser in slot 5 for its power setpoint. The
combiner's own settings for a slot carry the slot number instead: ``PL3`` is the power linked to slot 3's modulator,
``TTL3`` and ``AM3`` its digital and analog inputs.

What the hardware answers, from an L6cc (firmware 1.0.54) with LBX lasers (3.2.30) and an LCX (7.310):

- A setting is echoed as ``KEY=value`` (``CM=40.00``, ``TTL3=1``, ``P=200.0`` for ``PL3``); emission answers ``OK``.
- An LBX refuses with ``????``; an LCX with ``Bad Command`` or ``Bad query``; an empty slot with ``Not authorized``.
- An LCX answers ``INF?`` with ``Bad Command``, so it is found by ``?HID``, which gives its serial number.
- An LCX answers a power command with ``timeout10`` even when it applies it. A reply therefore never confirms a
  setting: every setter reads the value back.
- The combiner answers ``L`` and ``?L`` itself, within 1 ms; it passes the other commands to the laser.
- An LBX whose emission has been off for a second is busy after ``L 1`` for about 0.6 ms per mW of its power setpoint,
  in current control too: 4 ms at 5 mW, 32 at 50, 60 at 100, 110 at 190 (LBX-488-200, 4 of 4 each). A command sent
  then waits, and one that would wait over 87 ms is answered ``timeout10``, query or setting alike. The laser still
  applies a setting answered that way.
- A command sent as soon as ``L 1`` is answered can also get a reply cut short or garbled, which may still read as a
  number: ``.00``, ``00`` or ``0`` for ``0.00``, or ``????``. That happened in 23 of 48 starts at setpoints of 98 to
  98.5 mW, and in none of 70 at 97, 99, 100 or other setpoints from 30 to 121 mW, nor in 50 at 98.3 mW once 5 to 50
  ms had passed. So before ``L 1`` the hub reads the setpoint, and after it sends nothing until the laser is ready.
- After a ``timeout10`` the laser's own reply still comes, up to 25 ms later. The combiner gives it in place of the
  reply to a command sent before then, and drops it after. So the hub sends nothing for ``_LATE_S`` after a
  ``timeout10``, then asks a query again; a setting is left to its readback.
- ``CM`` and ``?SC`` both use percent of the nominal current, up to 125 %.
"""

import re
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from math import isclose, isfinite
from time import monotonic, sleep
from typing import Literal

from rigup.device import Device
from rigup.interface import fact, stream
from serial import SerialException

from vxl_drivers.serial import SerialTransport

type Family = Literal["LBX", "LCX"]

_PREFIX = re.compile(r"L[1-6]")
_LATE_S = 0.1
"""How long the hub sends nothing after a ``timeout10``, for the laser's late reply to arrive and be dropped: it came
up to 25 ms after the ``timeout10``, and a command sent 50 ms after it got its own reply."""
_STARTING_S = (0.01, 0.0007)
"""How long the hub sends an LBX nothing after ``L 1``: 10 ms, and 0.7 ms per mW of its power setpoint. That is over
its busy time by at least 15 %. Waiting 150 ms, the first reply came within 17 ms and whole at every setpoint from 5 to
200 mW, 10 of 10 each."""
_REFUSALS = ("????", "bad command", "bad query", "not authorized")
_ABSENT = "not authorized"


class Cmd(StrEnum):
    """Settings of the laser in a slot."""

    CURRENT_CONTROL = "ACC"
    ANALOG = "AM"
    DIGITAL = "TTL"
    EMISSION = "L"
    CURRENT = "CM"
    POWER = "P"


class Query(StrEnum):
    """Readings of the laser in a slot. Currents are in percent of the nominal current, powers in mW."""

    MODEL = "INF?"
    IDENTITY = "?HID"
    CURRENT_CONTROL = "?ACC"
    ANALOG = "?AM"
    DIGITAL = "?TTL"
    EMISSION = "?L"
    CURRENT_SETPOINT = "?SC"
    POWER_SETPOINT = "?SP"
    MAX_POWER = "?MAXLP"
    POWER = "?P"
    TEMPERATURE = "?BT"
    FAULT = "?F"


class Input(StrEnum):
    """The combiner's inputs for the modulator of a slot."""

    DIGITAL = "TTL"
    ANALOG = "AM"


class OxxiusError(ConnectionError):
    """A refused command, a reply that cannot be read, or a setting that did not read back."""


@dataclass(frozen=True)
class Slot:
    """A populated slot: its prefix, the family of its laser, and the model (LBX) or serial number (LCX)."""

    prefix: str
    family: Family
    model: str

    @property
    def label(self) -> str:
        return self.model if self.family == "LBX" else f"LCX {self.model}"


class OxxiusHub(Device, kind="generic"):
    """Own the combiner's serial port, find its lasers, and give each slot to 1 laser and its modulator to 1
    modulator.

    Each public method is 1 whole exchange: a query, or a setting and its readback. Once the hub has a controller,
    the lasers' calls run on the hub's thread, 1 at a time, so they never hold the port while waiting on each other."""

    def __init__(
        self,
        device_id: str,
        port: str,
        *,
        model: Literal["L4cc", "L6cc"] = "L6cc",
        baud: int = 9600,
        timeout_s: float = 1.0,
    ) -> None:
        super().__init__(device_id=device_id)
        if model not in ("L4cc", "L6cc"):
            raise ValueError("model must be L4cc or L6cc")
        if baud <= 0 or not isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("baud and timeout must be positive")
        self._port = port
        self._lock = threading.RLock()
        self._lasers: dict[str, str] = {}
        self._modulators: dict[str, str] = {}
        self._faulted = False
        self._closed = False
        self._transport = SerialTransport(port, baud=baud, timeout=timeout_s)
        try:
            self._transport.ser.write_timeout = timeout_s
            self._transport.drain_input()
            self._slots = self._discover(4 if model == "L4cc" else 6)
        except Exception:
            self._transport.close()
            self._closed = True
            raise
        self.log.info("Oxxius %s on %s: %s", model, port, self.installed_lasers)

    # -- slots and who has them ---------------------------------------------------------------------------------------

    @property
    @fact(label="Installed Lasers")
    def installed_lasers(self) -> dict[str, str]:
        """Each populated slot and its laser: the model of an LBX, the serial number of an LCX."""
        return {prefix: slot.label for prefix, slot in self._slots.items()}

    @property
    @stream(label="Reserved Lasers")
    def reserved_lasers(self) -> list[str]:
        with self._lock:
            return sorted(self._lasers)

    def reserve(self, prefix: str, owner: str, *, family: Family) -> str:
        """Give the laser in slot ``prefix`` to ``owner``, if it is of ``family``."""
        slot = self._slot(prefix, family)
        with self._lock:
            if (holder := self._lasers.get(slot.prefix)) is not None:
                raise ValueError(f"{slot.prefix} already belongs to {holder}")
            self._lasers[slot.prefix] = owner
        return slot.prefix

    def release(self, prefix: str, owner: str) -> None:
        with self._lock:
            if self._lasers.get(prefix) != owner:
                raise ValueError(f"{prefix} does not belong to {owner}")
            del self._lasers[prefix]

    def reserve_modulator(self, prefix: str, owner: str) -> str:
        """Give the combiner's modulator of an LCX slot to ``owner``; the laser of the slot is reserved apart."""
        slot = self._slot(prefix, "LCX")
        with self._lock:
            if (holder := self._modulators.get(slot.prefix)) is not None:
                raise ValueError(f"the modulator of {slot.prefix} already belongs to {holder}")
            self._modulators[slot.prefix] = owner
        return slot.prefix

    def release_modulator(self, prefix: str, owner: str) -> None:
        with self._lock:
            if self._modulators.get(prefix) != owner:
                raise ValueError(f"the modulator of {prefix} does not belong to {owner}")
            del self._modulators[prefix]

    # -- the laser in a slot ------------------------------------------------------------------------------------------

    def query(self, prefix: str, query: Query) -> str:
        return self._ask(f"{_checked(prefix)} {query}")

    def number(self, prefix: str, query: Query) -> float:
        return _number(self.query(prefix, query), query)

    def flag(self, prefix: str, query: Query) -> bool:
        return _flag(self.query(prefix, query), query)

    def flags(self, prefix: str, *queries: Query) -> list[bool]:
        """Read several flags of 1 slot together."""
        with self._transaction():
            return [self.flag(prefix, query) for query in queries]

    def set_number(self, prefix: str, cmd: Cmd, readback: Query, value: float, *, settle_s: float = 1.0) -> None:
        """Set a number and wait up to ``settle_s`` for it to read back, to the 0.05 the laser keeps."""
        if not isfinite(value):
            raise ValueError("a setting must be finite")
        with self._transaction():
            self._send(f"{_checked(prefix)} {cmd} {value:g}")
            self._confirm(lambda: isclose(self.number(prefix, readback), value, abs_tol=0.051), settle_s, cmd, value)

    def set_flag(self, prefix: str, cmd: Cmd, readback: Query, value: bool) -> None:
        with self._transaction():
            self._send(f"{_checked(prefix)} {cmd} {int(value)}")
            self._confirm(lambda: self.flag(prefix, readback) == value, 1.0, cmd, int(value))

    def emission(self, prefix: str) -> bool:
        """Whether the laser may emit. An LBX in digital control emits only while its input is high."""
        return self.flag(prefix, Query.EMISSION)

    def set_emission(self, prefix: str, on: bool) -> None:
        """Turn emission on or off. An LBX is busy as it turns on, so the port stays held until it is ready."""
        with self._transaction():
            starting = on and self._slots.get(prefix) is not None and self._slots[prefix].family == "LBX"
            setpoint = self.number(prefix, Query.POWER_SETPOINT) if starting else 0.0
            self.set_flag(prefix, Cmd.EMISSION, Query.EMISSION, on)
            if starting:
                sleep(_STARTING_S[0] + _STARTING_S[1] * setpoint)

    # -- the combiner's modulator of a slot ---------------------------------------------------------------------------

    def input(self, prefix: str, which: Input) -> bool:
        key = f"{which}{_slot_number(prefix)}"
        reply = self._ask(f"?{key}")
        name, _, value = reply.partition("=")
        if name != key:
            raise OxxiusError(f"?{key} answered {reply!r}")
        return _flag(value, key)

    def set_input(self, prefix: str, which: Input, on: bool) -> None:
        with self._transaction():
            self._send(f"{which}{_slot_number(prefix)} {int(on)}")
            self._confirm(lambda: self.input(prefix, which) == on, 1.0, which, int(on))

    def linked_power(self, prefix: str) -> float:
        """The power in mW that the combiner lets through the slot's modulator at full scale."""
        return _number(self._ask(f"?PL{_slot_number(prefix)}"), "?PL")

    def set_linked_power(self, prefix: str, value: float) -> None:
        if not isfinite(value) or value < 0:
            raise ValueError("linked power must be finite and nonnegative")
        with self._transaction():
            self._send(f"PL{_slot_number(prefix)} {value:.1f}")
            self._confirm(lambda: isclose(self.linked_power(prefix), value, abs_tol=0.051), 1.0, "PL", value)

    def dispose(self) -> None:
        """Stop every laser still reserved, then close the port. The rig closes the lasers first, so this stops only
        those whose own close failed."""
        with self._lock:
            if self._closed:
                return
            errors: list[Exception] = []
            for prefix in list(self._lasers):
                try:
                    self.set_emission(prefix, False)
                except Exception as error:
                    errors.append(error)
            self._closed = True
            self._transport.close()
        if errors:
            raise ExceptionGroup("Oxxius lasers did not all stop", errors)

    # -- the port -----------------------------------------------------------------------------------------------------

    @contextmanager
    def _transaction(self) -> Generator[None]:
        """Hold the port for a command and its readbacks. Reentrant on the same thread."""
        with self._lock, self._transport.transaction():
            if self._closed:
                raise OxxiusError(f"the Oxxius hub on {self._port} is closed")
            if self._faulted:
                raise OxxiusError(f"replies on {self._port} are out of step: reopen the combiner")
            yield

    def _exchange(self, message: str) -> str:
        """Send ``message`` and return its reply line as it came, refusals included. A failed exchange leaves the
        replies out of step, so the hub refuses every later one."""
        with self._transaction():
            payload = f"{message}\r".encode("ascii")
            try:
                written = self._transport.ser.write(payload)
                reply = self._transport.ser.read_until(b"\r\n", size=4096)
            except SerialException as error:
                self._faulted = True
                raise OxxiusError(f"The exchange of {message!r} on {self._port} failed.") from error
            if written != len(payload) or not reply.endswith(b"\r\n"):
                self._faulted = True
                raise OxxiusError(f"no whole reply to {message!r} from {self._port}: {reply!r}")
            try:
                text = reply[:-2].decode("ascii").strip()
            except UnicodeError:
                self._faulted = True
                raise OxxiusError(f"{message!r} answered {reply!r}") from None
            if _timed_out(text):
                self._let_late_reply_pass(message)
            return text

    def _let_late_reply_pass(self, message: str) -> None:
        """Send nothing for `_LATE_S` after a ``timeout10``, so the laser's late reply is not taken for the next one."""
        try:
            dropped = self._transport.drain_input(quiet_s=_LATE_S)
        except SerialException as error:
            self._faulted = True
            raise OxxiusError(f"The exchange of {message!r} on {self._port} failed.") from error
        if dropped:
            self.log.debug("dropped %d bytes that came after %r timed out", dropped, message)

    def _ask(self, message: str) -> str:
        """Send a query and return its value, asking once more after a ``timeout10``. A refusal raises."""
        with self._transaction():
            reply = self._exchange(message)
            if _timed_out(reply):
                reply = self._exchange(message)
        if _refused(reply) or _timed_out(reply):
            raise OxxiusError(f"{message!r} was refused: {reply!r}")
        return reply

    def _send(self, message: str) -> None:
        """Send a setting. A refusal raises; any other reply, ``timeout10`` included, leaves it to the readback."""
        reply = self._exchange(message)
        if _refused(reply):
            raise OxxiusError(f"{message!r} was refused: {reply!r}")

    def _confirm(self, check: Callable[[], bool], settle_s: float, what: str, value: float) -> None:
        deadline = monotonic() + settle_s
        while not check():
            if monotonic() >= deadline:
                raise OxxiusError(f"{what} {value} did not read back within {settle_s} s")
            sleep(0.05)

    def _discover(self, count: int) -> dict[str, Slot]:
        """Find the populated slots among the first ``count``. An LBX names its model; an LCX gives its serial."""
        found: dict[str, Slot] = {}
        for prefix in (f"L{n}" for n in range(1, count + 1)):
            reply = self._exchange(f"{prefix} {Query.MODEL}")
            if reply.casefold() == _ABSENT:
                continue
            if reply.upper().startswith("LBX"):
                found[prefix] = Slot(prefix, "LBX", reply)
                continue
            identity = self._exchange(f"{prefix} {Query.IDENTITY}")
            if _refused(identity):
                raise OxxiusError(f"{prefix} answers neither {Query.MODEL} ({reply!r}) nor {Query.IDENTITY}")
            found[prefix] = Slot(prefix, "LCX", identity.removesuffix(".000"))
        return found

    def _slot(self, prefix: str, family: Family) -> Slot:
        slot = self._slots.get(prefix.upper())
        if slot is None:
            found = ", ".join(f"{s.prefix} {s.label}" for s in self._slots.values()) or "none"
            raise ValueError(f"{prefix} has no laser (found: {found})")
        if slot.family != family:
            raise ValueError(f"{slot.prefix} holds an {slot.family} ({slot.label}), not an {family}")
        return slot


def _refused(reply: str) -> bool:
    return not reply or reply.casefold() in _REFUSALS or reply.upper().startswith("ERR")


def _timed_out(reply: str) -> bool:
    return reply.casefold().startswith("timeout")


def _checked(prefix: str) -> str:
    if not _PREFIX.fullmatch(prefix):
        raise ValueError(f"{prefix!r} is not a slot: use L1 to L6")
    return prefix


def _slot_number(prefix: str) -> str:
    return _checked(prefix)[1:]


def _number(text: str, what: str) -> float:
    try:
        value = float(text.strip().removesuffix("%"))
    except ValueError:
        raise OxxiusError(f"{what} answered {text!r}, not a number") from None
    if not isfinite(value):
        raise OxxiusError(f"{what} answered {text!r}")
    return value


def _flag(text: str, what: str) -> bool:
    if text not in ("0", "1"):
        raise OxxiusError(f"{what} answered {text!r}, not 0 or 1")
    return text == "1"


__all__ = ["Cmd", "Family", "Input", "OxxiusError", "OxxiusHub", "Query", "Slot"]
