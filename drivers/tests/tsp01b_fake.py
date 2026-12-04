"""A fake of Thorlabs' TLTSPB_64.dll (the ctypes function surface) and its thorFrameServer, modelled on driver
1.0.262 with a TSP01B (S/N M01221847) as measured: init fails with the communication-server error unless the
server's pipe is already up (the race the library loses on the test PC), an empty probe socket returns
"no such sensor", other channels and closed handles the system error, attributes 1 and 2 give the setting ranges."""

# ruff: noqa: N802 - the library's function names
from dataclasses import dataclass, field
from typing import Any

OK = 0
ERR_COMM_SERVER = 0xBFFC04FF - 2**32  # signed, as the library returns ViStatus
ERR_NO_SUCH_SENSOR = 0xBFFC08FB - 2**32
ERR_SYSTEM = 0xBFFF0000 - 2**32
WARN_NSUP_ATTR = 0x3FFF0084

MESSAGES = {
    OK: "",
    ERR_COMM_SERVER: "The driver has problems with the communication server.",
    ERR_NO_SUCH_SENSOR: "The device reported the requested sensor is not connected.",
    ERR_SYSTEM: "Unknown system error (miscellaneous error).",
    WARN_NSUP_ATTR: "The specified attribute state is not supported.",
}


def _set(ref: Any, value: float) -> None:
    """Write through a ctypes.byref()."""
    ref._obj.value = value


@dataclass
class FakeProcess:
    server: "FakeServer"
    args: list[str]
    exit_code: int | None = None

    def poll(self) -> int | None:
        return self.exit_code


@dataclass
class FakeServer:
    """thorFrameServer: its pipe comes up after ``startup_checks`` pipe checks once launched."""

    startup_checks: int = 3
    exit_code: int | None = None  # exit at once with this code instead of coming up
    up: bool = False
    launches: list[list[str]] = field(default_factory=list)
    _countdown: int | None = None

    def launch(self, args: list[str]) -> FakeProcess:
        self.launches.append(args)
        self._countdown = self.startup_checks
        return FakeProcess(self, args, self.exit_code)

    def pipe_up(self, resource: str) -> bool:
        assert resource == "4883_33018_M01221847"
        if not self.up and self._countdown is not None and self.exit_code is None:
            self._countdown -= 1
            if self._countdown <= 0:
                self.up = True
        return self.up


@dataclass
class FakeTLTSPB:
    serials: tuple[str, ...] = ("M01221847",)
    server: FakeServer = field(default_factory=FakeServer)
    temperatures: dict[int, float | None] = field(default_factory=lambda: {11: 22.5, 12: 21.4, 13: None})
    resistances: dict[int, float] = field(default_factory=lambda: {12: 11782.8, 13: 0.0})
    humidity: float = 31.6
    offsets: dict[int, float] = field(default_factory=lambda: {11: 0.235, 12: 0.0, 13: 0.0})
    humidity_offset: float = 0.813
    thermistors: dict[int, tuple[float, float, float]] = field(
        default_factory=lambda: {12: (10000.0, 25.0, 3988.0), 13: (10000.0, 25.0, 3988.0)}
    )
    init_failures: list[int] = field(default_factory=list)  # statuses for the next inits, even with the server up
    fail_next: int = 0  # status for the next measurement call
    open_handles: set[int] = field(default_factory=set)
    measurements: int = 0
    writes: list[tuple] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    _next_handle: int = 1

    # ---- helpers ----
    def _resource(self, serial: str) -> str:
        return f"4883_33018_{serial}"

    def _gate(self, handle: int) -> int:
        return OK if handle in self.open_handles else ERR_SYSTEM

    def _measure(self, handle: int) -> int:
        if (r := self._gate(handle)) != OK:
            return r
        self.measurements += 1
        if self.fail_next:
            code, self.fail_next = self.fail_next, 0
            return code
        return OK

    # ---- discovery ----
    def TLTSPB_findRsrc(self, _vi, count):
        _set(count, len(self.serials))
        return OK

    def TLTSPB_getRsrcName(self, _vi, index, name):
        if index >= len(self.serials):
            return ERR_SYSTEM
        name.value = self._resource(self.serials[index]).encode()
        return OK

    def TLTSPB_getRsrcInfo(self, _vi, index, model, serial, maker, in_use):
        if index >= len(self.serials):
            return ERR_SYSTEM
        model.value, serial.value, maker.value = b"TSP01B", self.serials[index].encode(), b"Thorlabs"
        _set(in_use, 1)  # always 1, as measured
        return OK

    # ---- sessions ----
    def TLTSPB_init(self, resource, _id_query, reset, handle):
        self.calls.append("init")
        assert reset == 0, "the driver must never reset the logger (EEPROM writes)"
        h = self._next_handle
        self._next_handle += 1
        _set(handle, h)  # the library hands out a handle even when init fails
        if self.init_failures:
            return self.init_failures.pop(0)
        if not self.server.up:
            return ERR_COMM_SERVER
        if resource.decode() not in {self._resource(s) for s in self.serials}:
            return ERR_SYSTEM
        self.open_handles.add(h)
        return OK

    def TLTSPB_close(self, handle):
        self.calls.append("close")
        self.open_handles.discard(handle)
        return OK  # closing twice returns 0 too

    def TLTSPB_errorMessage(self, _vi, status, text):
        text.value = MESSAGES.get(status, "Unknown error code").encode()
        return OK

    # ---- identity ----
    def TLTSPB_identificationQuery(self, h, maker, model, serial, firmware):
        if (r := self._gate(h)) != OK:
            return r
        maker.value, model.value, serial.value, firmware.value = b"Thorlabs", b"TSP01B", b"M01221847", b"1.0.0"
        return OK

    def TLTSPB_revisionQuery(self, h, driver, firmware):
        driver.value = b"1.0.262"  # the driver revision is filled in even without a session
        if (r := self._gate(h)) != OK:
            return r
        firmware.value = b"1.0.0"
        return OK

    def TLTSPB_getProductionDate(self, h, date):
        if (r := self._gate(h)) != OK:
            return r
        date.value = b"21.11.2024 09:07"
        return OK

    # ---- measurements ----
    def TLTSPB_measTemperature(self, h, channel, value):
        if channel not in self.temperatures:
            return ERR_SYSTEM
        if (r := self._measure(h)) != OK:
            return r
        t = self.temperatures[channel]
        if t is None:
            return ERR_NO_SUCH_SENSOR
        _set(value, t)
        return OK

    def TLTSPB_measHumidity(self, h, value):
        if (r := self._measure(h)) != OK:
            return r
        _set(value, self.humidity)
        return OK

    def TLTSPB_getTemperatureData(self, h, channel, attribute, value):
        if attribute == 0:
            return self.TLTSPB_measTemperature(h, channel, value)
        if (r := self._gate(h)) != OK:
            return r
        ranges = {11: (-40.0, 125.0), 12: (-17.9, 221.4), 13: (-17.9, 221.4)}
        _set(value, ranges[channel][attribute - 1])
        return OK

    def TLTSPB_getThermRes(self, h, channel, attribute, value):
        if (r := self._gate(h)) != OK:
            return r
        if channel not in self.resistances or attribute != 0:
            return ERR_SYSTEM
        _set(value, self.resistances[channel])
        return OK

    # ---- stored settings ----
    def _setting(self, h, attribute, value, current, lo, hi):
        if (r := self._gate(h)) != OK:
            return r
        if attribute == 3:
            return WARN_NSUP_ATTR
        _set(value, (current, lo, hi)[attribute])
        return OK

    def TLTSPB_getTempSensOffset(self, h, channel, attribute, value):
        if channel not in self.offsets:
            return ERR_SYSTEM
        return self._setting(h, attribute, value, self.offsets[channel], -10.0, 10.0)

    def TLTSPB_setTempSensOffset(self, h, channel, offset):
        if (r := self._gate(h)) != OK:
            return r
        self.writes.append(("offset", channel, offset))
        self.offsets[channel] = offset
        return OK

    def TLTSPB_getHumSensOffset(self, h, attribute, value):
        return self._setting(h, attribute, value, self.humidity_offset, -10.0, 10.0)

    def TLTSPB_setHumSensOffset(self, h, offset):
        if (r := self._gate(h)) != OK:
            return r
        self.writes.append(("humidity offset", offset))
        self.humidity_offset = offset
        return OK

    def TLTSPB_getThermistorExpParams(self, h, channel, attribute, r0, t0, beta):
        if (r := self._gate(h)) != OK:
            return r
        if channel not in self.thermistors:
            return ERR_SYSTEM
        values = (self.thermistors[channel], (50.0, -55.0, 1000.0), (250000.0, 150.0, 10000.0))[attribute]
        for ref, v in zip((r0, t0, beta), values, strict=True):
            _set(ref, v)
        return OK

    def TLTSPB_setThermistorExpParams(self, h, channel, r0, t0, beta):
        if (r := self._gate(h)) != OK:
            return r
        self.writes.append(("thermistor", channel, r0, t0, beta))
        self.thermistors[channel] = (r0, t0, beta)
        return OK
