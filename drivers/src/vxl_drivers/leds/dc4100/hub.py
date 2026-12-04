"""Hub for one DC4100 / DC4104: owns the serial connection, reserves its four channels, caches polled state."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from math import isfinite
from threading import RLock
from typing import Any

from rigup.device import Device
from rigup.interface import choice, fact, failsafe, integer, stream
from vxlib.poller import Poller

from vxl_drivers.leds.dc4100.box import (
    CHANNELS,
    DC4100,
    DC4100Error,
    OperationMode,
    SelectionMode,
    Status,
    resolve_port,
)

# How cached() reads a field the pollers have not filled yet: reader(box, channel)
_READERS: dict[str, Callable[[DC4100, Any], Any]] = {
    "status": lambda box, _ch: box.status(),
    "mode": lambda box, _ch: box.mode(),
    "output": DC4100.output,
    "current_ma": DC4100.current_ma,
    "limit_ma": DC4100.limit_ma,
    "max_limit_ma": DC4100.max_limit_ma,
}
_SELECTION = {"multi": SelectionMode.MULTI, "single": SelectionMode.SINGLE}
_MODE_NAMES = {
    OperationMode.CONSTANT_CURRENT: "constant current",
    OperationMode.BRIGHTNESS: "brightness",
    OperationMode.EXTERNAL: "external",
}


class ChannelReservedError(ValueError):
    def __init__(self, channel: int, owner: str) -> None:
        super().__init__(f"DC4100 channel {channel} is already reserved by {owner!r}")


class DC4100Hub(Device, kind="generic"):
    """Hub around one DC4100 unit; each :class:`~vxl_drivers.leds.dc4100.led.DC4100LED` reserves a channel.

    ``box`` is a :class:`DC4100`, a serial port (``COM13``) or the unit's serial number (``M00959046``, or the USB
    serial ``TL8CB9I1``). The operation mode is shared by all four channels, so the hub owns it: it can change only
    while every output is off. ``selection_mode`` ("multi" / "single") is applied when given; in single mode
    switching one channel on switches the others off. On open, a unit left in the front panel's brightness mode is
    put in constant-current mode, which the channel devices use. Closing the hub switches every output off.

    A fast poller (``poll_interval_s``) caches the status register and each reserved channel's output state; a slow
    one (5 s) caches the mode, setpoints and limits. Every write through the hub updates the cache at once, so the
    cache only lags changes made on the front panel. Streamed display properties read it; checks before a change
    read the unit.
    """

    SLOW_POLL_S = 5.0

    def __init__(
        self,
        box: DC4100 | str,
        device_id: str = "dc4100",
        *,
        selection_mode: str | None = None,
        poll_interval_s: float = 0.5,
    ) -> None:
        super().__init__(device_id=device_id)
        if not isfinite(poll_interval_s) or poll_interval_s <= 0:
            raise ValueError("poll_interval_s must be positive")
        if selection_mode is not None and selection_mode not in _SELECTION:
            raise ValueError(f"selection_mode must be one of {list(_SELECTION)}, got {selection_mode!r}")
        self._box = box if isinstance(box, DC4100) else DC4100(resolve_port(box))
        self._lock = RLock()  # reservations
        self._owners: dict[int, str] = {}
        self._cache_lock = RLock()
        self._cache: dict[Any, dict[str, Any]] = {ch: {} for ch in CHANNELS}
        self._cache["unit"] = {}
        self._closed = False
        self._confirmed_off = False
        try:
            if selection_mode is not None:
                self._box.set_selection_mode(_SELECTION[selection_mode])
            if self._box.mode() == OperationMode.BRIGHTNESS:
                self.log.warning("DC4100 was in brightness mode; switching to constant current")
                self._box.set_mode(OperationMode.CONSTANT_CURRENT)
            self._update_slow_state(all_channels=True)
            self._update_fast_state()
        except Exception:
            self._box.close()
            raise
        self._fast_poller = Poller(callback=self._update_fast_state, poll_interval_s=poll_interval_s)
        self._slow_poller = Poller(callback=self._update_slow_state, poll_interval_s=self.SLOW_POLL_S)
        self._fast_poller.start()
        self._slow_poller.start()
        i = self._box.identity
        self.log.info(f"{i.model} {i.serial_number} (firmware {i.firmware}) on {self._box.port}")

    # ---- polling ---------------------------------------------------------------------------
    def _store(self, key: Any, **values: Any) -> None:
        with self._cache_lock:
            self._cache[key].update(values)

    def _poll(self, key: Any, field: str, read: Any) -> None:
        """Refresh one cached value; a failed read costs that field for one tick, not the whole sample."""
        try:
            self._store(key, **{field: read()})
        except Exception:
            self.log.exception("Error polling %s", field)

    def _reserved(self) -> list[int]:
        with self._lock:
            return sorted(self._owners)

    def _update_fast_state(self) -> None:
        if self._closed:
            return
        self._poll("unit", "status", self._box.status)
        for ch in self._reserved():
            self._poll(ch, "output", lambda ch=ch: self._box.output(ch))

    def _update_slow_state(self, *, all_channels: bool = False) -> None:
        if self._closed:
            return
        self._poll("unit", "mode", self._box.mode)
        for ch in CHANNELS if all_channels else self._reserved():
            self._poll(ch, "current_ma", lambda ch=ch: self._box.current_ma(ch))
            self._poll(ch, "limit_ma", lambda ch=ch: self._box.limit_ma(ch))
            self._poll(ch, "max_limit_ma", lambda ch=ch: self._box.max_limit_ma(ch))

    def cached(self, channel: int | str, field: str) -> Any:
        """A cached value (``channel`` 1-4 or "unit"), read from the unit if it is not cached yet."""
        with self._cache_lock:
            value = self._cache[channel].get(field)
        if value is None:
            value = _READERS[field](self._box, channel)
            self._store(channel, **{field: value})
        return value

    # ---- reservations ----------------------------------------------------------------------
    @property
    def box(self) -> DC4100:
        return self._box

    def reserve(self, channel: int, owner: str) -> None:
        if channel not in CHANNELS:
            raise ValueError(f"DC4100 channel must be 1 to 4, got {channel!r}")
        with self._lock:
            if self._closed:
                raise RuntimeError("DC4100 hub is closed")
            if channel in self._owners:
                raise ChannelReservedError(channel, self._owners[channel])
            self._owners[channel] = owner
        self.log.info("Channel %d reserved by %s", channel, owner)

    def release(self, channel: int, owner: str) -> None:
        with self._lock:
            if self._owners.get(channel) != owner:
                raise ValueError(f"DC4100 channel {channel} is not reserved by {owner!r}")
            del self._owners[channel]

    def available_channels(self) -> list[int]:
        with self._lock:
            return [ch for ch in CHANNELS if ch not in self._owners]

    @property
    @stream(label="Reserved Channels")
    def reserved_channels(self) -> dict[int, str]:
        with self._lock:
            return dict(sorted(self._owners.items()))

    def confirmed_off(self) -> bool:
        """Whether closing the hub switched every output off (channel devices then have nothing to do)."""
        return self._confirmed_off

    @contextmanager
    def transaction(self) -> Generator[None]:
        """Hold the unit for a multi-command operation."""
        with self._box.t.transaction():
            if self._closed:
                raise RuntimeError("DC4100 hub is closed")
            yield

    # ---- writes that keep the cache current --------------------------------------------------
    def set_output(self, channel: int, on: bool) -> bool:
        """Switch one channel and return its readback. Every channel's state is re-read: in single selection mode
        switching one on switches the others off."""
        with self.transaction():
            self._box.set_output(channel, on)
            for ch in CHANNELS:
                self._store(ch, output=self._box.output(ch))
        return self.cached(channel, "output")

    def set_current_ma(self, channel: int, milliamps: int) -> int:
        with self.transaction():
            self._box.set_current_ma(channel, milliamps)
            value = self._box.current_ma(channel)
            self._store(channel, current_ma=value)
        return value

    def set_limit_ma(self, channel: int, milliamps: int) -> int:
        """Set the user limit; a setpoint above the new limit is clipped to it by the unit."""
        with self.transaction():
            self._box.set_limit_ma(channel, milliamps)
            value = self._box.limit_ma(channel)
            self._store(channel, limit_ma=value, current_ma=self._box.current_ma(channel))
        return value

    def set_max_limit_ma(self, channel: int, milliamps: int) -> int:
        with self.transaction():
            self._box.set_max_limit_ma(channel, milliamps)
            value = self._box.max_limit_ma(channel)
            self._store(
                channel,
                max_limit_ma=value,
                limit_ma=self._box.limit_ma(channel),
                current_ma=self._box.current_ma(channel),
            )
        return value

    def set_operation_mode(self, mode: OperationMode, *, restart: int | None = None) -> None:
        """Change the mode of all four channels; refused while any output is on.

        ``restart`` names the channel that asks for the change: if it is on, it is switched off for the change and
        on again afterwards, all in one transaction. Any other channel that is on still refuses the change."""
        with self.transaction():
            on = [ch for ch in CHANNELS if self._box.output(ch)]
            if others := [ch for ch in on if ch != restart]:
                raise RuntimeError(
                    f"DC4100 channel(s) {others} are on; the operation mode applies to every channel, "
                    "so switch them off"
                )
            if on:
                self.set_output(on[0], False)
            self._box.set_mode(mode)
            value = self._box.mode()
            self._store("unit", mode=value)
            if value != mode:
                raise DC4100Error(f"M {mode.value}", f"mode reads {value.name} after setting {mode.name}")
            if on:
                self.set_output(on[0], True)

    # ---- unit properties -------------------------------------------------------------------
    @property
    @fact(label="Manufacturer")
    def manufacturer(self) -> str:
        return self._box.identity.manufacturer

    @property
    @fact(label="Model")
    def model(self) -> str:
        return self._box.identity.model

    @property
    @fact(label="Serial Number")
    def serial_number(self) -> str:
        return self._box.identity.serial_number

    @property
    @fact(label="Firmware Version")
    def firmware_version(self) -> str:
        return self._box.identity.firmware

    @property
    @fact(label="Port")
    def port(self) -> str:
        return self._box.port

    @property
    @stream(label="Operation Mode")
    def operation_mode(self) -> str:
        """Shared by all channels: constant current (software), external (analog input) or brightness (panel)."""
        return _MODE_NAMES[self.cached("unit", "mode")]

    @choice(options=list(_SELECTION))
    @stream("slow", label="Selection Mode")
    def selection_mode(self) -> str:
        """multi: several channels can be on; single: switching one channel on switches the others off. Changing it
        switches every output off (measured)."""
        return {v: k for k, v in _SELECTION.items()}[self._box.selection_mode()]

    @selection_mode.setter
    def selection_mode(self, value: str) -> None:
        with self.transaction():
            self._box.set_selection_mode(_SELECTION[value])
            for ch in CHANNELS:
                self._store(ch, output=self._box.output(ch))

    @integer(minimum=0, maximum=100, step=1)
    @stream("slow", label="Display Brightness", units="%")
    def display_brightness_percent(self) -> int:
        return self._box.display_brightness()

    @display_brightness_percent.setter
    def display_brightness_percent(self, value: int) -> None:
        with self.transaction():
            self._box.set_display_brightness(value)

    @property
    def status(self) -> Status:
        return self.cached("unit", "status")

    @property
    @stream(label="Status Register")
    def status_register(self) -> int:
        return self.status.register

    @property
    @stream(label="Faults")
    def faults(self) -> list[str]:
        """Unit and channel conditions from the status register (supply, temperature, no / open LED, limit)."""
        status = self.status
        return status.unit_faults() + [f for ch in CHANNELS for f in status.channel_faults(ch)]

    @failsafe(label="All Off")
    def all_off(self) -> None:
        """Switch every channel's output off."""
        with self.transaction():
            self._box.set_output(None, False)
            for ch in CHANNELS:
                self._store(ch, output=False)

    def dispose(self) -> None:
        """Stop polling, switch every output off and close the port; report failures after trying everything."""
        if self._closed:
            return
        errors: list[Exception] = []
        for stop in (self._fast_poller.stop, self._slow_poller.stop):
            try:
                stop()
            except Exception as e:
                errors.append(e)
        try:
            self.all_off()
            self._confirmed_off = True
        except Exception as e:
            errors.append(e)
        with self._box.t.transaction():
            self._closed = True
            self._box.close()
        if errors:
            raise ExceptionGroup("DC4100 hub shutdown failed", errors)
