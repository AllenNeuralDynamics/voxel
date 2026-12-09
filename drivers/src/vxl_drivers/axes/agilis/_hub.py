"""Shared serial connection to a Newport Agilis AG-UC2 or AG-UC8 controller."""

import re
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass

from rigup.device import Device
from vxl_drivers.serial import SerialTransport

BAUD = 921_600
TERMINATOR = b"\r\n"
COMMAND_GAP_S = 0.01
"""The pause after each command: the controller drops a command that follows another too closely."""

DEFAULT_TIMEOUT_S = 1.0

ERRORS = {
    -1: "unknown command",
    -2: "axis out of range",
    -3: "wrong format for the parameter",
    -4: "parameter out of range",
    -5: "not allowed in local mode",
    -6: "not allowed in the current state",
}

READY, STEPPING, JOGGING, MOVING_TO_LIMIT = 0, 1, 2, 3
"""The axis states ``TS`` gives."""


class AgilisCommunicationError(ConnectionError):
    """The controller did not answer, or answered something unexpected."""


class AgilisCommandError(RuntimeError):
    """The controller refused a command: ``TE`` gave an error code."""

    def __init__(self, command: str, code: int) -> None:
        super().__init__(f"Agilis refused {command!r}: error {code} ({ERRORS.get(code, 'unknown')})")
        self.code = code


class AgilisBusyError(RuntimeError):
    """An AG-UC8 cannot change channel while an axis of the current channel moves."""


class AgilisAxisAlreadyReservedError(ValueError):
    """Another driver already owns this channel and axis."""


@dataclass
class _Seen:
    """What was last read from an axis, for reads while its channel cannot be selected."""

    steps: int | None = None
    limit: bool = False


class AgilisHub(Device, kind="generic"):
    """Own the serial port of 1 AG-UC2 or AG-UC8 controller, keep it in remote mode, and select channels for the axes
    that share it.

    While an axis of 1 channel of an AG-UC8 moves, the controller cannot select another channel. The axes of the
    other channels cannot move then either, so a read of them gives ready, their last step count and their last limit
    switch state, and a command to them raises :class:`AgilisBusyError`.
    """

    def __init__(self, port: str, *, device_id: str = "agilis", timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        super().__init__(device_id=device_id)
        if timeout_s <= 0:
            raise ValueError(f"Agilis timeout_s must be positive, got {timeout_s}")
        self._transport = SerialTransport(port=port, baud=BAUD, timeout=timeout_s)
        self._lock = threading.RLock()
        self._closed = False
        self._reserved: set[tuple[int, int]] = set()
        self._seen: dict[tuple[int, int], _Seen] = {}
        with ExitStack() as opening:
            opening.callback(self._transport.close)
            self._transport.drain_input()
            self._firmware = self._ask("VE")
            model = re.search(r"UC([28])(?:PC)?\b", self._firmware, re.IGNORECASE)
            if model is None:
                raise AgilisCommunicationError(f"{self.id}: unrecognized Agilis controller {self._firmware!r}")
            self._channels = 4 if model[1] == "8" else 1
            self._channel: int | None = 1 if self._channels == 1 else None
            try:
                self._send("MR")
            except OSError:
                # The front panel may already be locked even if the MR acknowledgement was lost.
                self._try_send("ML")
                raise
            opening.pop_all()

    # -- facts ------------------------------------------------------------------------------------------------------

    @property
    def firmware(self) -> str:
        """The controller's firmware version, such as ``AG-UC8 v2.2.1``."""
        return self._firmware

    @property
    def channels(self) -> int:
        """4 on an AG-UC8, 1 on an AG-UC2."""
        return self._channels

    # -- axis reservations ------------------------------------------------------------------------------------------

    def reserve_axis(self, channel: int, axis: int) -> None:
        if not 1 <= channel <= self._channels:
            raise ValueError(f"{self.id} has channels 1..{self._channels}, not {channel}")
        if axis not in (1, 2):
            raise ValueError(f"an Agilis channel has axes 1 and 2, not {axis}")
        with self._lock:
            if (channel, axis) in self._reserved:
                raise AgilisAxisAlreadyReservedError(f"channel {channel} axis {axis} of {self.id} is already in use")
            self._reserved.add((channel, axis))
            self._seen.setdefault((channel, axis), _Seen())

    def release_axis(self, channel: int, axis: int) -> None:
        with self._lock:
            self._reserved.discard((channel, axis))
            self._seen.pop((channel, axis), None)

    # -- commands for 1 axis ----------------------------------------------------------------------------------------

    def command(self, channel: int, axis: int, verb: str, value: str | int = "") -> None:
        """Send ``<axis><verb><value>`` on ``channel`` and raise if the controller refuses it."""
        text = f"{axis}{verb}{value}"
        with self._lock:
            self._select(channel)
            self._send(text)

    def query_int(self, channel: int, axis: int, verb: str, value: str = "") -> int:
        """Send ``<axis><verb><value>`` on ``channel`` and give the number of its reply."""
        with self._lock:
            self._select(channel)
            return self._ask_int(f"{axis}{verb}{value}", f"{axis}{verb}")

    def state(self, channel: int, axis: int) -> int:
        """The axis state: ready, stepping, jogging or moving to a limit. An axis whose channel is not selected is
        ready."""
        with self._lock:
            if not self._try_select(channel):
                return READY
            return self._ask_int(f"{axis}TS", f"{axis}TS")

    def steps(self, channel: int, axis: int) -> int:
        """Steps forward minus steps backward since power-up or the last zero (``TP``). Not readable while the axis
        moves to a limit: then, and while another channel moves, the last value read."""
        with self._lock:
            seen = self._seen.setdefault((channel, axis), _Seen())
            if self._try_select(channel) and self._ask_int(f"{axis}TS", f"{axis}TS") != MOVING_TO_LIMIT:
                seen.steps = self._ask_int(f"{axis}TP", f"{axis}TP")
            if seen.steps is None:
                raise AgilisBusyError(f"channel {channel} axis {axis} of {self.id} has not been read yet")
            return seen.steps

    def zero(self, channel: int, axis: int) -> None:
        """Make the step count 0 here (``ZP``)."""
        with self._lock:
            self.command(channel, axis, "ZP")
            self._seen.setdefault((channel, axis), _Seen()).steps = 0

    def limit_active(self, channel: int, axis: int) -> bool:
        """Whether the axis's limit switch is closed (``PH``). A device without one never closes it."""
        with self._lock:
            seen = self._seen.setdefault((channel, axis), _Seen())
            if self._try_select(channel):
                state = self._ask_int("PH", "PH")
                seen.limit = bool(state & axis)  # PH1: axis 1, PH2: axis 2, PH3: both
            return seen.limit

    def stop(self, channel: int, axis: int) -> None:
        """Stop the axis (``ST``). An axis whose channel is not selected is not moving."""
        with self._lock:
            if self._selected_channel() == channel:
                self._send(f"{axis}ST")

    # -- lifecycle --------------------------------------------------------------------------------------------------

    def dispose(self) -> None:
        """Stop the selected channel, give the front panel back (local mode) and close the port."""
        with self._lock:
            if self._closed:
                return
            try:
                for command in ("1ST", "2ST", "ML"):
                    self._try_send(command)
            finally:
                self._transport.close()
                self._closed = True

    # -- wire -------------------------------------------------------------------------------------------------------

    def _try_select(self, channel: int) -> bool:
        try:
            self._select(channel)
        except AgilisBusyError:
            return False
        return True

    def _select(self, channel: int) -> None:
        if not 1 <= channel <= self._channels:
            raise ValueError(f"{self.id} has channels 1..{self._channels}, not {channel}")
        current = self._selected_channel()
        if current == channel:
            return
        for axis in (1, 2):
            if self._ask_int(f"{axis}TS", f"{axis}TS") != READY:
                raise AgilisBusyError(
                    f"{self.id}: channel {current} axis {axis} is moving, cannot select channel {channel}"
                )
        self._remember(current)
        # CC may switch the hardware even if its acknowledgement never arrives.
        self._channel = None
        self._send(f"CC{channel}")
        self._channel = channel

    def _selected_channel(self) -> int:
        if self._channel is None:
            channel = self._ask_int("CC?", "CC")
            if not 1 <= channel <= self._channels:
                raise AgilisCommunicationError(f"{self.id}: unexpected selected channel {channel}")
            self._channel = channel
        return self._channel

    def _remember(self, channel: int) -> None:
        """Read the step counts and limit switches of the reserved axes of the selected ``channel``."""
        axes = [axis for axis in (1, 2) if (channel, axis) in self._reserved]
        if not axes:
            return
        state = self._ask_int("PH", "PH")
        for axis in axes:
            seen = self._seen.setdefault((channel, axis), _Seen())
            seen.steps = self._ask_int(f"{axis}TP", f"{axis}TP")
            seen.limit = bool(state & axis)

    def _send(self, text: str) -> None:
        with self._transport.transaction() as port:
            port.write(text.encode("ascii") + TERMINATOR)
            port.flush()
        time.sleep(COMMAND_GAP_S)
        code = self._ask_int("TE", "TE")
        if code != 0:
            raise AgilisCommandError(text, code)

    def _try_send(self, text: str) -> None:
        try:
            self._send(text)
        except Exception:
            self.log.exception("%s: %s failed during cleanup", self.id, text)

    def _ask(self, text: str) -> str:
        with self._transport.transaction() as port:
            port.reset_input_buffer()
            port.write(text.encode("ascii") + TERMINATOR)
            port.flush()
            raw = port.read_until(TERMINATOR)
        time.sleep(COMMAND_GAP_S)
        if not raw.endswith(TERMINATOR):
            raise AgilisCommunicationError(f"{self.id}: no reply to {text!r} (got {raw!r})")
        return raw.decode("ascii", errors="replace").strip()

    def _ask_int(self, text: str, prefix: str) -> int:
        reply = self._ask(text)
        match = re.fullmatch(re.escape(prefix) + r"\s*([+-]?\d+)", reply)
        if match is None:
            raise AgilisCommunicationError(f"{self.id}: unexpected reply {reply!r} to {text!r}")
        return int(match.group(1))


__all__ = [
    "BAUD",
    "JOGGING",
    "MOVING_TO_LIMIT",
    "READY",
    "STEPPING",
    "AgilisAxisAlreadyReservedError",
    "AgilisBusyError",
    "AgilisCommandError",
    "AgilisCommunicationError",
    "AgilisHub",
]
