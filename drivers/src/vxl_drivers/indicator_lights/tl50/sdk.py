"""ctypes binding for Banner Engineering's TL50 Pro USB library (``Tl50UsbLibraryx64.dll``, header v1.0).

The library is Banner's, built for the TL50 RGB IO-Link tower light behind its FTDI USB cable; it is not
redistributed here. Point ``TL50_DLL`` (or the driver's ``dll_path``) at the DLL, or put it on the DLL search path.
Windows only: Banner ships a Linux command-line tool, not a library.

What the library does, as measured with DLL 1.0 on a TL50 on COM12:

* Every call is a write; nothing can be read back from the light (state, segment count, custom values).
* ``InitByPort`` takes ~0.4 s and returns the COM number; each segment command takes ~0.19 s.
* After ``Deinit`` the port is gone for ~5 s: ``InitByPort`` returns ``FAILED_PORT_OPEN`` (-2) at once, then
  takes ~4 s to succeed (the library imports ``FT_CyclePort``; a USB re-enumeration fits). :meth:`connect` retries.
* Calls before init return ``FAILED_NO_INIT`` (-7). A segment outside 0..9 returns ``FAILED_WRITE`` (-3) at once.
* Every segment 0..9 is acknowledged whatever the light has, and so are out-of-range colors and animations: the
  library and the light check nothing, so :class:`TL50Library` validates every value before calling.
* The library holds one connection per process (``Init`` / ``Deinit`` take no handle).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import platform
import threading
import time
from enum import IntEnum
from pathlib import Path
from typing import Any

ENV_DLL = "TL50_DLL"
DLL_NAMES = {"64bit": "Tl50UsbLibraryx64", "32bit": "Tl50UsbLibraryWin32"}
SEGMENTS = range(10)  # the library's segment index range; the light's own count is configured
CONNECT_TIMEOUT_S = 10.0
CONNECT_RETRY_S = 0.25


class Color(IntEnum):
    GREEN = 0
    RED = 1
    ORANGE = 2
    AMBER = 3
    YELLOW = 4
    LIME_GREEN = 5
    SPRING_GREEN = 6
    CYAN = 7
    SKY_BLUE = 8
    BLUE = 9
    VIOLET = 10
    MAGENTA = 11
    ROSE = 12
    WHITE = 13
    CUSTOM_1 = 14  # set with SetCustomColor1
    CUSTOM_2 = 15


class Animation(IntEnum):
    OFF = 0
    STEADY = 1
    FLASH = 2
    TWO_COLOR_FLASH = 3
    HALF_HALF = 4
    HALF_HALF_ROTATE = 5
    CHASE = 6
    INTENSITY_SWEEP = 7


class Intensity(IntEnum):
    HIGH = 0
    LOW = 1
    MEDIUM = 2
    OFF = 3
    CUSTOM = 4  # set with SetCustomIntensity


class Speed(IntEnum):
    STANDARD = 0
    FAST = 1
    SLOW = 2
    CUSTOM = 3  # set with SetCustomSpeed


class FlashPattern(IntEnum):
    NORMAL = 0
    STROBE = 1
    THREE_PULSE = 2
    SOS = 3
    RANDOM = 4


class Direction(IntEnum):
    COUNTERCLOCKWISE = 0
    CLOCKWISE = 1


class Audible(IntEnum):
    OFF = 0
    STEADY = 1
    PULSED = 2
    SOS = 3


class CommReturn(IntEnum):
    SUCCESS = 0
    PORT_NOT_FOUND = -1
    PORT_OPEN = -2  # the port exists but could not be opened (in use?)
    WRITE = -3
    READ = -4
    CHECKSUM = -5
    NACK = -6  # the light declined the command
    NO_INIT = -7


_RETRY = (CommReturn.PORT_NOT_FOUND, CommReturn.PORT_OPEN)  # while the port re-enumerates
_MEANING = {
    CommReturn.PORT_NOT_FOUND: "port not found",
    CommReturn.PORT_OPEN: "port exists but could not be opened (in use by another program?)",
    CommReturn.WRITE: "write to the light failed",
    CommReturn.READ: "read from the light failed",
    CommReturn.CHECKSUM: "reply checksum wrong",
    CommReturn.NACK: "the light declined the command",
    CommReturn.NO_INIT: "not connected",
}


class TL50Error(RuntimeError):
    def __init__(self, call: str, code: int) -> None:
        self.call = call
        self.code = code
        try:
            meaning = _MEANING[CommReturn(code)]
        except ValueError:
            meaning = "unknown return value"
        super().__init__(f"TL50 {call}: {meaning} ({code})")


def find_dll(dll_path: str | os.PathLike[str] | None = None) -> str:
    """The library path: ``dll_path``, else ``$TL50_DLL``, else the DLL name on the system search path."""
    for path in (dll_path, os.environ.get(ENV_DLL)):
        if path:
            if not Path(path).is_file():
                raise FileNotFoundError(f"TL50 library not found at {path}")
            return str(path)
    if platform.system() != "Windows":
        raise OSError("Banner's TL50 USB library is Windows-only")
    name = DLL_NAMES[platform.architecture()[0]]
    found = ctypes.util.find_library(name)
    if not found:
        raise FileNotFoundError(
            f"{name}.dll not found: set {ENV_DLL} or the driver's dll_path to Banner's TL50 USB library"
        )
    return found


def _declare(lib: Any) -> Any:
    i, u8 = ctypes.c_int, ctypes.c_ubyte
    sig = {
        "Init": [],
        "InitByPort": [i],
        "Deinit": [],
        "SetSegmentSolid": [i, i],
        "SetSegmentOff": [i],
        "SetSegment": [i] * 9,
        "SetSegmentAdvanced": [i, ctypes.POINTER(u8)],
        "SetAudible": [i],
        "SetCustomColor1": [u8] * 3,
        "SetCustomColor2": [u8] * 3,
        "SetCustomIntensity": [i],
        "SetCustomSpeed": [i],
    }
    for name, args in sig.items():
        fn = getattr(lib, name)
        fn.argtypes = args
        fn.restype = i
    lib.GetDllVersion.argtypes = []
    lib.GetDllVersion.restype = ctypes.c_ushort
    return lib


def load_library(path: str) -> Any:
    """The DLL with its functions declared."""
    return _declare(ctypes.CDLL(path))


def _check_enum(kind: type[IntEnum], value: int) -> int:
    return int(kind(value))  # ValueError for an out-of-range value, which the light would accept


def _check_segment(segment: int) -> int:
    if segment not in SEGMENTS:
        raise ValueError(f"segment {segment} outside 0..9")
    return segment


def _check_byte(name: str, value: int) -> int:
    if not 0 <= value <= 255:
        raise ValueError(f"{name} {value} outside 0..255")
    return value


class TL50Library:
    """One connection through the library. Values are checked here; a non-zero return raises :class:`TL50Error`.

    The library keeps a single connection per process, so only one :class:`TL50Library` can be open at a time.
    ``lib`` replaces the loaded DLL (tests).
    """

    _open_lock = threading.Lock()
    _open: TL50Library | None = None

    def __init__(self, dll_path: str | os.PathLike[str] | None = None, *, lib: Any = None) -> None:
        self._lib = lib if lib is not None else load_library(find_dll(dll_path))
        self._lock = threading.Lock()
        self.port: int | None = None

    # ---- connection ----
    def connect(self, port: int | None = None, timeout_s: float = CONNECT_TIMEOUT_S) -> int:
        """Open the light on COM``port``, or let the library pick the port. Returns the COM number.

        For ~5 s after a disconnect the port is not there or refuses to open (the library cycles the USB device);
        those two failures are retried until ``timeout_s``.
        """
        with TL50Library._open_lock:
            if TL50Library._open is not None and TL50Library._open is not self:
                raise RuntimeError(f"the TL50 library already has a connection (COM{TL50Library._open.port})")
            deadline = time.monotonic() + timeout_s
            while True:
                with self._lock:
                    r = self._lib.Init() if port is None else self._lib.InitByPort(int(port))
                if r > 0 or r not in _RETRY or time.monotonic() >= deadline:
                    break
                time.sleep(CONNECT_RETRY_S)
            if r <= 0:
                raise TL50Error("Init" if port is None else f"InitByPort({port})", r)
            self.port = r
            TL50Library._open = self
        return r

    def disconnect(self) -> None:
        with TL50Library._open_lock:
            if TL50Library._open is not self:
                return
            try:
                self._call("Deinit")
            finally:
                TL50Library._open = None
                self.port = None

    @property
    def connected(self) -> bool:
        return TL50Library._open is self

    @property
    def version(self) -> str:
        v = int(self._lib.GetDllVersion())
        return f"{v >> 8}.{v & 0xFF}"

    def _call(self, name: str, *args: Any) -> None:
        with self._lock:
            r = getattr(self._lib, name)(*args)
        if r != CommReturn.SUCCESS:
            raise TL50Error(f"{name}{args}", r)

    # ---- segments ----
    def set_segment(
        self,
        segment: int,
        animation: Animation,
        color1: Color,
        intensity1: Intensity = Intensity.HIGH,
        speed: Speed = Speed.STANDARD,
        flash_pattern: FlashPattern = FlashPattern.NORMAL,
        color2: Color = Color.GREEN,
        intensity2: Intensity = Intensity.HIGH,
        direction: Direction = Direction.CLOCKWISE,
    ) -> None:
        self._call(
            "SetSegment",
            _check_segment(segment),
            _check_enum(Animation, animation),
            _check_enum(Color, color1),
            _check_enum(Intensity, intensity1),
            _check_enum(Speed, speed),
            _check_enum(FlashPattern, flash_pattern),
            _check_enum(Color, color2),
            _check_enum(Intensity, intensity2),
            _check_enum(Direction, direction),
        )

    def set_segment_solid(self, segment: int, color: Color) -> None:
        self._call("SetSegmentSolid", _check_segment(segment), _check_enum(Color, color))

    def set_segment_off(self, segment: int) -> None:
        self._call("SetSegmentOff", _check_segment(segment))

    def set_audible(self, audible: Audible) -> None:
        self._call("SetAudible", _check_enum(Audible, audible))

    # ---- values stored in the light (persist across power cycles) ----
    def set_custom_color(self, which: int, red: int, green: int, blue: int) -> None:
        """The red:green:blue ratio of CUSTOM_1 (``which`` 1) or CUSTOM_2; brightness is the intensity's."""
        if which not in (1, 2):
            raise ValueError("custom color is 1 or 2")
        rgb = [_check_byte(n, v) for n, v in zip(("red", "green", "blue"), (red, green, blue), strict=True)]
        self._call(f"SetCustomColor{which}", *rgb)

    def set_custom_intensity(self, percent: int) -> None:
        """Duty cycle of Intensity.CUSTOM, 0-100 %. Perceived brightness is roughly logarithmic in it."""
        if not 0 <= percent <= 100:
            raise ValueError(f"custom intensity {percent} outside 0..100 %")
        self._call("SetCustomIntensity", int(percent))

    def set_custom_speed(self, dhz: int) -> None:
        """Rate of Speed.CUSTOM in decihertz, 5-200 (0.5-20 Hz)."""
        if not 5 <= dhz <= 200:
            raise ValueError(f"custom speed {dhz} dHz outside 5..200")
        self._call("SetCustomSpeed", int(dhz))
