"""Banner Engineering TL50 Pro tower light with USB, as a Voxel device."""

import os
import re
from dataclasses import asdict, dataclass, replace
from enum import IntEnum
from threading import RLock
from typing import Any, override

from rigup.device import Device
from rigup.interface import action, choice, fact, integer, stream

from vxl_drivers.indicator_lights.tl50.sdk import (
    CONNECT_TIMEOUT_S,
    Animation,
    Audible,
    Color,
    Direction,
    FlashPattern,
    Intensity,
    Speed,
    TL50Library,
)


def _name(member: IntEnum) -> str:
    return member.name.lower().replace("_", " ")


def _names(kind: type[IntEnum]) -> list[str]:
    return [_name(m) for m in kind]


def _parse[E: IntEnum](kind: type[E], value: str | int | E) -> E:
    """An enum member from its name ("lime green", "LIME_GREEN", "lime-green"), its value or itself."""
    if isinstance(value, kind):
        return value
    if isinstance(value, int):
        return kind(value)
    key = re.sub(r"[\s\-]+", "_", value.strip()).upper()
    try:
        return kind[key]
    except KeyError:
        raise ValueError(f"{value!r} is not a {kind.__name__}: one of {', '.join(_names(kind))}") from None


def _port_number(port: str | int | None) -> int | None:
    if port is None or isinstance(port, int):
        return port
    m = re.fullmatch(r"(?:COM)?(\d+)", port.strip(), re.IGNORECASE)
    if not m:
        raise ValueError(f"port {port!r}: give a COM port such as COM12 (Banner's library is Windows-only)")
    return int(m.group(1))


@dataclass(frozen=True)
class SegmentState:
    """What a segment was last told to show. ``speed`` applies to the moving animations, ``flash_pattern`` to the
    two flashes, the second color to two-color flash / half-half / rotate / chase, ``direction`` to rotate / chase /
    sweep."""

    animation: Animation = Animation.OFF
    color: Color = Color.GREEN
    intensity: Intensity = Intensity.HIGH
    speed: Speed = Speed.STANDARD
    flash_pattern: FlashPattern = FlashPattern.NORMAL
    color2: Color = Color.GREEN
    intensity2: Intensity = Intensity.HIGH
    direction: Direction = Direction.CLOCKWISE

    def names(self) -> dict[str, str]:
        return {k: _name(v) for k, v in asdict(self).items()}


_FIELDS: dict[str, type[IntEnum]] = {
    "animation": Animation,
    "color": Color,
    "intensity": Intensity,
    "speed": Speed,
    "flash_pattern": FlashPattern,
    "color2": Color,
    "intensity2": Intensity,
    "direction": Direction,
}


class TL50IndicatorLight(Device, kind="indicator_light"):
    """A TL50 Pro tower light on its USB cable, through Banner's library (see :mod:`.sdk`).

    ``port`` is the cable's COM port (``COM12`` or ``12``); ``None`` lets the library find it. ``segments`` is how many
    light segments the tower has (1 to 10): the light cannot report it. Opening switches every segment and the
    audible off, so the driver starts from a known state. For ~5 s after a close the port is unavailable; opening
    retries for ``connect_timeout_s``.

    Nothing can be read from the light, so every property reports what the driver last sent. The segment properties
    (animation, color, ...) act on ``selected_segment``; each change re-sends that segment's whole state, taking
    ~0.2 s. The ``set_*`` commands address any segment directly. Custom color, intensity and speed are stored in the
    light and survive power cycles; until set this session they are reported as unknown.

    Banner's library allows one connection per process, so one TL50 per process.
    """

    def __init__(
        self,
        device_id: str,
        port: str | int | None = None,
        *,
        segments: int = 1,
        dll_path: str | os.PathLike[str] | None = None,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        library: TL50Library | None = None,
    ) -> None:
        if not 1 <= segments <= 10:
            raise ValueError(f"segments {segments} outside 1..10")
        number = _port_number(port)
        super().__init__(device_id)
        self._lock = RLock()
        self._lib = library or TL50Library(dll_path)
        self._segments = segments
        self._selected = 0
        self._state = {s: SegmentState() for s in range(segments)}
        self._audible = Audible.OFF
        self._custom: dict[str, Any] = {"color 1": None, "color 2": None, "intensity_percent": None, "speed_hz": None}
        self._port = self._lib.connect(number, connect_timeout_s)
        try:
            self.all_off()
        except Exception:
            self._lib.disconnect()
            raise
        self.log.info("TL50 on COM%s, %s segment(s), library %s", self._port, segments, self._lib.version)

    # ---- commands ----
    @action(label="Set Segment", desc="Show an animation on one segment (names as the segment properties use).")
    def set_segment(
        self,
        segment: int,
        animation: str = "steady",
        color: str = "green",
        intensity: str = "high",
        speed: str = "standard",
        flash_pattern: str = "normal",
        color2: str = "green",
        intensity2: str = "high",
        direction: str = "clockwise",
    ) -> dict[str, str]:
        values = {
            "animation": animation,
            "color": color,
            "intensity": intensity,
            "speed": speed,
            "flash_pattern": flash_pattern,
            "color2": color2,
            "intensity2": intensity2,
            "direction": direction,
        }
        parsed: dict[str, Any] = {k: _parse(_FIELDS[k], v) for k, v in values.items()}
        state = SegmentState(**parsed)
        self._send(self._check_segment(segment), state)
        return state.names()

    @action(label="Set Solid", desc="Steady color on a segment (all segments when none is given).")
    def set_solid(self, color: str, segment: int | None = None, intensity: str = "high") -> None:
        c, i = _parse(Color, color), _parse(Intensity, intensity)
        for s in self._targets(segment):
            self._send(s, SegmentState(Animation.STEADY, c, i))

    @action(label="Set Flash", desc="Flash a color on a segment (all segments when none is given).")
    def set_flash(
        self, color: str, segment: int | None = None, speed: str = "standard", flash_pattern: str = "normal"
    ) -> None:
        state = SegmentState(
            Animation.FLASH, _parse(Color, color), speed=_parse(Speed, speed),
            flash_pattern=_parse(FlashPattern, flash_pattern),
        )  # fmt: skip
        for s in self._targets(segment):
            self._send(s, state)

    @action(label="Off", desc="Switch a segment off (all segments when none is given).")
    def off(self, segment: int | None = None) -> None:
        for s in self._targets(segment):
            with self._lock:
                self._lib.set_segment_off(s)
                self._state[s] = replace(self._state[s], animation=Animation.OFF)

    @action(label="All Off", desc="Switch every segment and the audible off.")
    def all_off(self) -> None:
        with self._lock:
            self.off()
            self.audible = "off"

    @action(label="Set Custom Color", desc="Red:green:blue ratio of 'custom 1' or 'custom 2' (kept by the light).")
    def set_custom_color(self, which: int, red: int, green: int, blue: int) -> None:
        with self._lock:
            self._lib.set_custom_color(which, red, green, blue)
            self._custom[f"color {which}"] = (red, green, blue)

    @action(label="Set Custom Intensity", desc="Duty cycle of the 'custom' intensity, 0-100 % (kept by the light).")
    def set_custom_intensity(self, percent: int) -> None:
        with self._lock:
            self._lib.set_custom_intensity(percent)
            self._custom["intensity_percent"] = percent

    @action(label="Set Custom Speed", desc="Rate of the 'custom' speed, 0.5-20 Hz in 0.1 Hz steps (kept by the light).")
    def set_custom_speed_hz(self, hz: float) -> None:
        dhz = round(hz * 10)
        with self._lock:
            self._lib.set_custom_speed(dhz)
            self._custom["speed_hz"] = dhz / 10

    # ---- selected segment ----
    @integer(minimum=0, maximum=lambda self: self._segments - 1, step=1)
    @stream(label="Selected Segment", desc="Segment the animation, color, ... properties act on (0 = bottom).")
    def selected_segment(self) -> int:
        return self._selected

    @selected_segment.setter
    def selected_segment(self, segment: int) -> None:
        self._selected = self._check_segment(segment)

    def _get(self, field: str) -> str:
        return _name(getattr(self._state[self._selected], field))

    def _put(self, field: str, value: str) -> None:
        with self._lock:
            s = self._selected
            changed: dict[str, Any] = {field: _parse(_FIELDS[field], value)}
            self._send(s, replace(self._state[s], **changed))

    @choice(options=_names(Animation))
    @stream(label="Animation", desc="Selected segment's animation; 'off' switches it off.")
    def animation(self) -> str:
        return self._get("animation")

    @animation.setter
    def animation(self, value: str) -> None:
        self._put("animation", value)

    @choice(options=_names(Color))
    @stream(label="Color", desc="Selected segment's main color.")
    def color(self) -> str:
        return self._get("color")

    @color.setter
    def color(self, value: str) -> None:
        self._put("color", value)

    @choice(options=_names(Intensity))
    @stream(label="Intensity", desc="Brightness of the main color.")
    def intensity(self) -> str:
        return self._get("intensity")

    @intensity.setter
    def intensity(self, value: str) -> None:
        self._put("intensity", value)

    @choice(options=_names(Speed))
    @stream(label="Speed", desc="Pace of flash, two-color flash, rotate, chase and sweep.")
    def speed(self) -> str:
        return self._get("speed")

    @speed.setter
    def speed(self, value: str) -> None:
        self._put("speed", value)

    @choice(options=_names(FlashPattern))
    @stream(label="Flash Pattern", desc="Pattern of flash and two-color flash.")
    def flash_pattern(self) -> str:
        return self._get("flash_pattern")

    @flash_pattern.setter
    def flash_pattern(self, value: str) -> None:
        self._put("flash_pattern", value)

    @choice(options=_names(Color))
    @stream(label="Second Color", desc="Second color of two-color flash, half-half, rotate and chase.")
    def color2(self) -> str:
        return self._get("color2")

    @color2.setter
    def color2(self, value: str) -> None:
        self._put("color2", value)

    @choice(options=_names(Intensity))
    @stream(label="Second Intensity", desc="Brightness of the second color.")
    def intensity2(self) -> str:
        return self._get("intensity2")

    @intensity2.setter
    def intensity2(self, value: str) -> None:
        self._put("intensity2", value)

    @choice(options=_names(Direction))
    @stream(label="Direction", desc="Direction of rotate, chase and sweep.")
    def direction(self) -> str:
        return self._get("direction")

    @direction.setter
    def direction(self, value: str) -> None:
        self._put("direction", value)

    # ---- whole light ----
    @choice(options=_names(Audible))
    @stream(label="Audible", desc="Sound from the audible segment, when the tower has one.")
    def audible(self) -> str:
        return _name(self._audible)

    @audible.setter
    def audible(self, value: str) -> None:
        a = _parse(Audible, value)
        with self._lock:
            self._lib.set_audible(a)
            self._audible = a

    @property
    @stream(label="Segment States", desc="What each segment was last told to show.")
    def segment_states(self) -> dict[int, dict[str, str]]:
        return {s: st.names() for s, st in self._state.items()}

    @property
    @stream(label="Custom Values", desc="Custom colors, intensity and speed set this session (None: unknown).")
    def custom_values(self) -> dict[str, Any]:
        return dict(self._custom)

    @property
    @fact(label="Segments")
    def segments(self) -> int:
        return self._segments

    @property
    @fact(label="Port")
    def port(self) -> str:
        return f"COM{self._port}"

    @property
    @fact(label="Library Version")
    def library_version(self) -> str:
        return self._lib.version

    @property
    @fact(label="Model")
    def model(self) -> str:
        return "Banner TL50 Pro with USB"

    @override
    def dispose(self) -> None:
        """Switch everything off and release the port. Safe to call twice."""
        with self._lock:
            if not self._lib.connected:
                return
            try:
                self.all_off()
            except Exception:
                self.log.exception("TL50: could not switch the light off on dispose")
            finally:
                self._lib.disconnect()

    # ---- internals ----
    def _check_segment(self, segment: int) -> int:
        if not 0 <= segment < self._segments:
            raise ValueError(f"segment {segment} outside 0..{self._segments - 1} (segments={self._segments})")
        return segment

    def _targets(self, segment: int | None) -> list[int]:
        return list(range(self._segments)) if segment is None else [self._check_segment(segment)]

    def _send(self, segment: int, state: SegmentState) -> None:
        with self._lock:
            if state.animation == Animation.OFF:
                self._lib.set_segment_off(segment)
            else:
                self._lib.set_segment(
                    segment, state.animation, state.color, state.intensity, state.speed, state.flash_pattern,
                    state.color2, state.intensity2, state.direction,
                )  # fmt: skip
            self._state[segment] = state
