"""Fixtures shared by the driver tests."""

from dataclasses import dataclass, field
from typing import Any

import pytest


@dataclass
class FakeTL50Dll:
    """A fake of Banner's TL50 USB library (the ctypes function surface), modelled on DLL 1.0 as measured on a TL50 on
    COM12: calls before init return -7, a segment outside 0..9 returns -3, everything else is acknowledged (0) without
    any range check, Init/InitByPort return the COM number. It also records what a light would show."""

    ports: tuple[int, ...] = (12,)
    connected: int | None = None
    segments: dict[int, Any] = field(default_factory=dict)  # segment -> SetSegment arguments, or "off"
    audible: int | None = None
    custom: dict[str, object] = field(default_factory=dict)
    calls: list[tuple] = field(default_factory=list)
    fail_next: int = 0  # return this from the next segment/audible call (e.g. -3)

    def _log(self, name, *args):
        self.calls.append((name, *args))

    def _gate(self, segment=None):
        if self.connected is None:
            return -7
        if segment is not None and not 0 <= segment <= 9:
            return -3
        if self.fail_next:
            code, self.fail_next = self.fail_next, 0
            return code
        return 0

    # ---- library functions ----
    def GetDllVersion(self):  # noqa: N802 - the library's names
        return 0x0100

    def Init(self):  # noqa: N802 - the library's names
        self._log("Init")
        if not self.ports:
            return -1
        self.connected = self.ports[0]
        return self.connected

    def InitByPort(self, port):  # noqa: N802 - the library's names
        self._log("InitByPort", port)
        if port not in self.ports:
            return -1
        self.connected = port
        return port

    def Deinit(self):  # noqa: N802 - the library's names
        self._log("Deinit")
        if self.connected is None:
            return -7
        self.connected = None
        return 0

    def SetSegment(self, segment, *args):  # noqa: N802 - the library's names
        self._log("SetSegment", segment, *args)
        r = self._gate(segment)
        if r == 0:
            self.segments[segment] = args
        return r

    def SetSegmentSolid(self, segment, color):  # noqa: N802 - the library's names
        self._log("SetSegmentSolid", segment, color)
        r = self._gate(segment)
        if r == 0:
            self.segments[segment] = (1, color)
        return r

    def SetSegmentOff(self, segment):  # noqa: N802 - the library's names
        self._log("SetSegmentOff", segment)
        r = self._gate(segment)
        if r == 0:
            self.segments[segment] = "off"
        return r

    def SetAudible(self, audible):  # noqa: N802 - the library's names
        self._log("SetAudible", audible)
        r = self._gate()
        if r == 0:
            self.audible = audible
        return r

    def _custom(self, key, value):
        self._log(key, value)
        r = self._gate()
        if r == 0:
            self.custom[key] = value
        return r

    def SetCustomColor1(self, r, g, b):  # noqa: N802 - the library's names
        return self._custom("color1", (r, g, b))

    def SetCustomColor2(self, r, g, b):  # noqa: N802 - the library's names
        return self._custom("color2", (r, g, b))

    def SetCustomIntensity(self, percent):  # noqa: N802 - the library's names
        return self._custom("intensity", percent)

    def SetCustomSpeed(self, dhz):  # noqa: N802 - the library's names
        return self._custom("speed", dhz)


@pytest.fixture
def tl50_dll() -> FakeTL50Dll:
    """A fake of Banner's TL50 USB library with a light on COM12."""
    return FakeTL50Dll()
