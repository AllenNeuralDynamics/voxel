r"""ctypes binding for Thorlabs' TSP01 Rev. B library, ``TLTSPB_64.dll`` (``TLTSPB.h``, driver 1.0.262).

Thorlabs' TSP01 software installs the library in ``C:\Program Files\IVI Foundation\VISA\Win64\Bin``; it is found
there, or through ``TSP01B_DLL`` or the driver's ``dll_path``. Windows only. The Rev. A logger (USB PID 0x80F8,
``TLTSP_64.dll``) speaks another protocol and is not supported.

What the library does, as measured on a TSP01B (S/N M01221847, firmware 1.0.0, USB PID 0x80FA) with driver 1.0.262:

* **Communication server.** The library does not open the USB HID device itself. ``TLTSPB_init`` starts
  ``%ProgramData%\Thorlabs\ThorFrame\thorFrameServer.exe <resource> <resource> NULL NULL`` and connects to it over
  the named pipe ``\\.\pipe\thorPipe<resource>``. The server takes about 2.3 s to open the HID device before it
  listens, and then waits 2 s for a client. ``TLTSPB_init`` waits about 2.3 s for the pipe, so on the test PC it
  lost the race every time and failed with 0xBFFC04FF, "The driver has problems with the communication server".
  :meth:`TLTSPB.open` therefore starts the server itself when its pipe is missing, waits for the pipe, and only then
  calls ``TLTSPB_init``, which connects at once.
* The server exits about 3 s after its last session closes. Sessions opened in that window, and sessions from other
  processes, share it. Several sessions to one device can be open at once.
* **Resource names** are ``<vid>_<pid>_<serial>`` in decimal, e.g. ``4883_33018_M01221847``. ``getRsrcInfo``
  reports every device as in use, open or not, so that flag is ignored.
* **Timing.** Each measurement takes about 110 ms: ``measTemperature``, ``measHumidity``, and ``get*Data`` with
  attribute 0 all measure. ``getThermRes`` attribute 0 returns the resistance of the last probe measurement in about
  4 ms. Attributes 1 and 2 (minimum and maximum) return in about 4 ms. Attribute 3 (default) returns warning
  0x3FFF0084 (attribute state not supported).
* **Channels.** 11 is the internal sensor (the one that also measures humidity); 12 and 13 are the external
  thermistor probe sockets TH1 and TH2. An empty socket returns 0xBFFC08FB (no such sensor). Any other channel
  returns 0xBFFF0000.
* **Stored settings.** The temperature offset of each channel (-10 to 10 K), the humidity offset (-10 to 10 %RH)
  and the probes' exponential thermistor parameters (R0 50 to 250000 Ω, T0 -55 to 150 °C, beta 1000 to 10000 K;
  default 10 kΩ, 25 °C, 3988 K) are kept in the logger. The test unit came with offsets of 0.235 K (internal) and
  0.813 %RH. Thorlabs notes that the logger's EEPROM has a limited number of writes, so the driver writes only on an
  explicit set and never resets the device.
* A closed handle returns 0xBFFF0000; closing twice returns 0.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import platform
import subprocess
import threading
import time
from dataclasses import dataclass
from enum import IntEnum
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

log = logging.getLogger("tsp01b")

ENV_DLL = "TSP01B_DLL"
ENV_SERVER = "TSP01B_SERVER"
DLL_NAME = "TLTSPB_64.dll"
DEFAULT_DLL = Path(r"C:\Program Files\IVI Foundation\VISA\Win64\Bin") / DLL_NAME
SERVER_RELATIVE = Path("Thorlabs") / "ThorFrame" / "thorFrameServer.exe"
PIPE_PREFIX = "thorPipe"
CONNECT_TIMEOUT_S = 10.0
_POLL_S = 0.02
_BUFFER = 256
_ERROR_BUFFER = 512

# ViStatus values, unsigned (TLTSPB.h, TLTSP_Defines.h, visa.h)
ERR_COMM_SERVER = 0xBFFC04FF  # VI_DRIVER_FRAME_SERV_ERROR: no connection to thorFrameServer
ERR_NO_SUCH_SENSOR = 0xBFFC08FB  # VI_INSTR_ERR_NO_SUCH_SENSOR: probe socket empty
ERR_SYSTEM = 0xBFFF0000  # VI_ERROR_SYSTEM_ERROR: invalid channel, closed handle


class Channel(IntEnum):
    INTERNAL = 11  # TLTSP_TEMPER_CHANNEL_1, the sensor that also measures humidity
    PROBE_1 = 12  # external thermistor socket TH1
    PROBE_2 = 13  # external thermistor socket TH2


PROBES = (Channel.PROBE_1, Channel.PROBE_2)


class Attribute(IntEnum):
    VALUE = 0  # TLTSP_ATTR_SET_VAL: a new measurement (or the set value of a setting)
    MINIMUM = 1
    MAXIMUM = 2


class TSP01BError(RuntimeError):
    """A failed library call, with the library's status code and message."""

    def __init__(self, call: str, status: int, message: str) -> None:
        self.call = call
        self.status = status & 0xFFFFFFFF
        self.message = message
        super().__init__(f"TSP01B {call}: {message} (0x{self.status:08X})")


class SensorMissingError(TSP01BError):
    """The channel's probe socket is empty."""


@dataclass(frozen=True)
class DeviceInfo:
    index: int
    resource: str
    model: str
    serial_number: str
    manufacturer: str


@dataclass(frozen=True)
class Identity:
    manufacturer: str
    model: str
    serial_number: str
    firmware: str
    driver: str
    production_date: str


@dataclass(frozen=True)
class ThermistorParameters:
    """Exponential (beta) model of a probe thermistor: R(T) = R0 * exp(beta * (1/T - 1/T0))."""

    r0_ohm: float
    t0_c: float
    beta_k: float


class _Process(Protocol):
    def poll(self) -> int | None: ...


def find_dll(dll_path: str | os.PathLike[str] | None = None) -> str:
    """The library path: ``dll_path``, else ``$TSP01B_DLL``, else Thorlabs' install folder, else the search path."""
    for path in (dll_path, os.environ.get(ENV_DLL)):
        if path:
            if not Path(path).is_file():
                raise FileNotFoundError(f"TSP01B library not found at {path}")
            return str(path)
    if platform.system() != "Windows":
        raise OSError("Thorlabs' TSP01B library is Windows-only")
    if DEFAULT_DLL.is_file():
        return str(DEFAULT_DLL)
    found = ctypes.util.find_library(DLL_NAME.removesuffix(".dll"))
    if not found:
        raise FileNotFoundError(
            f"{DLL_NAME} not found: install Thorlabs' TSP01 software, or set {ENV_DLL} or the driver's dll_path"
        )
    return found


def find_server(server_path: str | os.PathLike[str] | None = None) -> Path | None:
    """``thorFrameServer.exe``: ``server_path``, else ``$TSP01B_SERVER``, else Thorlabs' ProgramData folder.

    ``None`` when it is not installed, in which case ``TLTSPB_init`` is left to start it.
    """
    for path in (server_path, os.environ.get(ENV_SERVER)):
        if path:
            if not Path(path).is_file():
                raise FileNotFoundError(f"thorFrameServer not found at {path}")
            return Path(path)
    default = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / SERVER_RELATIVE
    return default if default.is_file() else None


def _declare(lib: Any) -> Any:
    h, st, u16, i16, u32, f64 = (
        ctypes.c_uint32, ctypes.c_int32, ctypes.c_uint16, ctypes.c_int16, ctypes.c_uint32, ctypes.c_double,
    )  # fmt: skip
    s, pf, pu16 = ctypes.c_char_p, ctypes.POINTER(f64), ctypes.POINTER(u16)
    sig = {
        "TLTSPB_findRsrc": [h, ctypes.POINTER(u32)],
        "TLTSPB_getRsrcName": [h, u32, s],
        "TLTSPB_getRsrcInfo": [h, u32, s, s, s, pu16],
        "TLTSPB_init": [s, u16, u16, ctypes.POINTER(h)],
        "TLTSPB_close": [h],
        "TLTSPB_errorMessage": [h, st, s],
        "TLTSPB_identificationQuery": [h, s, s, s, s],
        "TLTSPB_revisionQuery": [h, s, s],
        "TLTSPB_getProductionDate": [h, s],
        "TLTSPB_measTemperature": [h, u16, pf],
        "TLTSPB_measHumidity": [h, pf],
        "TLTSPB_getTemperatureData": [h, u16, i16, pf],
        "TLTSPB_getHumidityData": [h, i16, pf],
        "TLTSPB_getThermRes": [h, u16, i16, pf],
        "TLTSPB_getTempSensOffset": [h, u16, i16, pf],
        "TLTSPB_setTempSensOffset": [h, u16, f64],
        "TLTSPB_getHumSensOffset": [h, i16, pf],
        "TLTSPB_setHumSensOffset": [h, f64],
        "TLTSPB_getThermistorExpParams": [h, u16, i16, pf, pf, pf],
        "TLTSPB_setThermistorExpParams": [h, u16, f64, f64, f64],
    }
    for name, args in sig.items():
        fn = getattr(lib, name)
        fn.argtypes = args
        fn.restype = st
    return lib


_loaded: dict[str, Any] = {}
_load_lock = threading.Lock()


def load_library(path: str) -> Any:
    """The DLL with its functions declared, loaded once per process."""
    with _load_lock:
        if path not in _loaded:
            _loaded[path] = _declare(ctypes.CDLL(path))
        return _loaded[path]


def _pipe_up(resource: str) -> bool:
    # Listing the pipe namespace does not touch the pipe; opening it to test would use up the server's one connect.
    return f"{PIPE_PREFIX}{resource}" in os.listdir("\\\\.\\pipe\\")  # noqa: PTH208 - the pipe namespace


def _launch(args: list[str]) -> _Process:
    return subprocess.Popen(  # noqa: S603 - the server path is Thorlabs' install or an explicit setting
        args,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _text(buffer: ctypes.Array[ctypes.c_char]) -> str:
    return buffer.value.decode("ascii", errors="replace").strip()


class TLTSPB:
    """The loaded library: device discovery and opening :class:`Session` objects.

    ``lib`` replaces the DLL, and ``pipe_up`` / ``launch`` the server's pipe check and process start (tests).
    """

    def __init__(
        self,
        dll_path: str | os.PathLike[str] | None = None,
        *,
        server_path: str | os.PathLike[str] | None = None,
        lib: Any = None,
        pipe_up: Callable[[str], bool] | None = None,
        launch: Callable[[list[str]], _Process] | None = None,
    ) -> None:
        if lib is None:
            self._lib = load_library(find_dll(dll_path))
            self._server = find_server(server_path)
        else:  # a stand-in library: the server is whatever ``launch`` starts
            self._lib = lib
            self._server = Path(server_path or "thorFrameServer.exe")
        self._pipe_up = pipe_up or _pipe_up
        self._launch = launch or _launch
        self._lock = threading.Lock()

    # ---- calls -------------------------------------------------------------------------------
    def message(self, status: int) -> str:
        buf = ctypes.create_string_buffer(_ERROR_BUFFER)
        self._lib.TLTSPB_errorMessage(0, ctypes.c_int32(status & 0xFFFFFFFF).value, buf)
        return _text(buf) or "unknown status"

    def call(self, name: str, *args: Any) -> int:
        """Call ``TLTSPB_<name>``; raise :class:`TSP01BError` for an error status, log a warning status."""
        status = int(getattr(self._lib, f"TLTSPB_{name}")(*args))
        if status < 0:
            message = self.message(status)
            kind = SensorMissingError if status & 0xFFFFFFFF == ERR_NO_SUCH_SENSOR else TSP01BError
            raise kind(name, status, message)
        if status > 0:
            log.debug("TLTSPB_%s warning 0x%08X: %s", name, status, self.message(status))
        return status

    # ---- discovery -----------------------------------------------------------------------------
    def devices(self) -> list[DeviceInfo]:
        """Every TSP01B the library can see."""
        with self._lock:
            count = ctypes.c_uint32()
            self.call("findRsrc", 0, ctypes.byref(count))
            found = []
            for i in range(count.value):
                name = ctypes.create_string_buffer(_BUFFER)
                self.call("getRsrcName", 0, i, name)
                model, serial, maker = (ctypes.create_string_buffer(_BUFFER) for _ in range(3))
                in_use = ctypes.c_uint16()  # always 1 with driver 1.0.262, open or not
                self.call("getRsrcInfo", 0, i, model, serial, maker, ctypes.byref(in_use))
                found.append(DeviceInfo(i, _text(name), _text(model), _text(serial), _text(maker)))
            return found

    def find(self, serial_number: str | None = None) -> DeviceInfo:
        """The device with ``serial_number``, or the only one attached when it is None."""
        devices = self.devices()
        if serial_number is None:
            if len(devices) != 1:
                listed = ", ".join(d.serial_number for d in devices) or "none"
                raise ValueError(f"{len(devices)} TSP01B devices attached ({listed}): give the serial number")
            return devices[0]
        for d in devices:
            if d.serial_number == serial_number:
                return d
        listed = ", ".join(d.serial_number for d in devices) or "none"
        raise ValueError(f"No TSP01B with serial number {serial_number!r}; attached: {listed}")

    # ---- sessions ------------------------------------------------------------------------------
    def open(self, serial_number: str | None = None, *, timeout_s: float = CONNECT_TIMEOUT_S) -> Session:
        """Open a session, starting the communication server first when its pipe is missing (see module notes).

        Tries twice: a server that is just shutting down (about 3 s after the last close elsewhere) refuses the
        first connection.
        """
        info = self.find(serial_number)
        deadline = time.monotonic() + timeout_s
        for attempt in (1, 2):
            self._start_server(info.resource, deadline)
            handle = ctypes.c_uint32()
            with self._lock:
                status = int(self._lib.TLTSPB_init(info.resource.encode("ascii"), 1, 0, ctypes.byref(handle)))
            if status >= 0:
                return Session(self, handle.value, info)
            with self._lock:
                self._lib.TLTSPB_close(handle.value)  # frees the library's slot for the failed session
            if status & 0xFFFFFFFF != ERR_COMM_SERVER or attempt == 2 or time.monotonic() >= deadline:
                raise TSP01BError(f"init({info.resource})", status, self.message(status))
            log.warning("TSP01B %s: no connection to the communication server, retrying", info.serial_number)
        raise AssertionError("unreachable")

    def _start_server(self, resource: str, deadline: float) -> None:
        if self._pipe_up(resource):
            return
        if self._server is None:
            log.warning("thorFrameServer.exe not found; leaving TLTSPB_init to start it")
            return
        process = self._launch([str(self._server), resource, resource, "NULL", "NULL"])
        while not self._pipe_up(resource):
            if (code := process.poll()) is not None:
                raise TSP01BError(f"server({resource})", ERR_COMM_SERVER, f"thorFrameServer exited with code {code}")
            if time.monotonic() >= deadline:
                raise TSP01BError(f"server({resource})", ERR_COMM_SERVER, "timed out waiting for thorFrameServer")
            time.sleep(_POLL_S)


class Session:
    """One open TSP01B. Thread-safe: calls on a session are serialized."""

    def __init__(self, library: TLTSPB, handle: int, info: DeviceInfo) -> None:
        self._library = library
        self._handle: int | None = handle
        self.info = info
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._handle is not None

    def close(self) -> None:
        """Close the session; repeated calls are harmless. The server exits by itself about 3 s later."""
        with self._lock:
            if self._handle is None:
                return
            handle, self._handle = self._handle, None
            self._library.call("close", handle)

    def _call(self, name: str, *args: Any) -> int:
        with self._lock:
            if self._handle is None:
                raise RuntimeError(f"TSP01B {self.info.serial_number} is closed")
            return self._library.call(name, self._handle, *args)

    def _real(self, name: str, *args: Any) -> float:
        value = ctypes.c_double()
        self._call(name, *args, ctypes.byref(value))
        if not isfinite(value.value):
            raise TSP01BError(name, ERR_SYSTEM, f"non-finite value {value.value}")
        return value.value

    # ---- identity ----------------------------------------------------------------------------
    def identity(self) -> Identity:
        maker, model, serial, firmware = (ctypes.create_string_buffer(_BUFFER) for _ in range(4))
        self._call("identificationQuery", maker, model, serial, firmware)
        driver, firmware2 = ctypes.create_string_buffer(_BUFFER), ctypes.create_string_buffer(_BUFFER)
        self._call("revisionQuery", driver, firmware2)
        date = ctypes.create_string_buffer(_BUFFER)
        self._call("getProductionDate", date)
        return Identity(_text(maker), _text(model), _text(serial), _text(firmware), _text(driver), _text(date))

    # ---- measurements (about 110 ms each) ------------------------------------------------------
    def temperature_c(self, channel: Channel) -> float:
        """Measure one channel; :class:`SensorMissingError` for an empty probe socket."""
        return self._real("measTemperature", int(Channel(channel)))

    def humidity_percent(self) -> float:
        return self._real("measHumidity")

    def resistance_ohm(self, probe: Channel) -> float:
        """Thermistor resistance from the probe's last measurement (no new measurement)."""
        return self._real("getThermRes", int(_probe(probe)), int(Attribute.VALUE))

    def temperature_limits_c(self, channel: Channel) -> tuple[float, float]:
        ch = int(Channel(channel))
        return (
            self._real("getTemperatureData", ch, int(Attribute.MINIMUM)),
            self._real("getTemperatureData", ch, int(Attribute.MAXIMUM)),
        )

    # ---- stored settings (written to the logger's EEPROM) -------------------------------------
    def temperature_offset_k(self, channel: Channel, attribute: Attribute = Attribute.VALUE) -> float:
        return self._real("getTempSensOffset", int(Channel(channel)), int(attribute))

    def set_temperature_offset_k(self, channel: Channel, offset_k: float) -> None:
        lo, hi = (self.temperature_offset_k(channel, a) for a in (Attribute.MINIMUM, Attribute.MAXIMUM))
        _check_range("temperature offset", offset_k, lo, hi, "K")
        self._call("setTempSensOffset", int(Channel(channel)), float(offset_k))

    def humidity_offset_percent(self, attribute: Attribute = Attribute.VALUE) -> float:
        return self._real("getHumSensOffset", int(attribute))

    def set_humidity_offset_percent(self, offset: float) -> None:
        lo, hi = (self.humidity_offset_percent(a) for a in (Attribute.MINIMUM, Attribute.MAXIMUM))
        _check_range("humidity offset", offset, lo, hi, "%RH")
        self._call("setHumSensOffset", float(offset))

    def thermistor(self, probe: Channel, attribute: Attribute = Attribute.VALUE) -> ThermistorParameters:
        r0, t0, beta = ctypes.c_double(), ctypes.c_double(), ctypes.c_double()
        self._call(
            "getThermistorExpParams", int(_probe(probe)), int(attribute),
            ctypes.byref(r0), ctypes.byref(t0), ctypes.byref(beta),
        )  # fmt: skip
        return ThermistorParameters(r0.value, t0.value, beta.value)

    def set_thermistor(self, probe: Channel, parameters: ThermistorParameters) -> None:
        lo, hi = self.thermistor(probe, Attribute.MINIMUM), self.thermistor(probe, Attribute.MAXIMUM)
        _check_range("R0", parameters.r0_ohm, lo.r0_ohm, hi.r0_ohm, "ohm")
        _check_range("T0", parameters.t0_c, lo.t0_c, hi.t0_c, "°C")
        _check_range("beta", parameters.beta_k, lo.beta_k, hi.beta_k, "K")
        self._call(
            "setThermistorExpParams", int(_probe(probe)),
            float(parameters.r0_ohm), float(parameters.t0_c), float(parameters.beta_k),
        )  # fmt: skip


def _probe(channel: Channel) -> Channel:
    channel = Channel(channel)
    if channel not in PROBES:
        raise ValueError(f"{channel.name.lower()} is not a probe channel: thermistor settings apply to probe 1 and 2")
    return channel


def _check_range(name: str, value: float, lo: float, hi: float, units: str) -> None:
    if not isfinite(value) or not lo <= value <= hi:
        raise ValueError(f"{name} {value} {units} outside {lo:g} to {hi:g} {units}")
