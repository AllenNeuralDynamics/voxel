"""Thorlabs TSP01 Rev. B temperature and humidity logger, as a Voxel temperature sensor."""

import os
from dataclasses import asdict
from threading import RLock
from typing import override

from rigup.interface import action, choice, fact, query, stream

from vxl.devices.temperature_sensor import TemperatureSensor
from vxl_drivers.temperature_sensors.tsp01b.sdk import (
    CONNECT_TIMEOUT_S,
    PROBES,
    TLTSPB,
    Channel,
    Identity,
    SensorMissingError,
    Session,
    ThermistorParameters,
)

CHANNEL_NAMES = {Channel.INTERNAL: "internal", Channel.PROBE_1: "probe1", Channel.PROBE_2: "probe2"}
_ALIASES = {"main": Channel.INTERNAL, "th1": Channel.PROBE_1, "th2": Channel.PROBE_2}  # classic voxel names


def parse_channel(value: str | int | Channel) -> Channel:
    """A channel from its name (``internal``, ``probe1``, ``probe2``; ``main``, ``TH1``, ``TH2``) or number."""
    if isinstance(value, int):
        return Channel(value)
    key = value.strip().lower().replace(" ", "").replace("_", "")
    for channel, name in CHANNEL_NAMES.items():
        if key == name:
            return channel
    if key in _ALIASES:
        return _ALIASES[key]
    raise ValueError(f"{value!r} is not a TSP01B channel: one of {', '.join(CHANNEL_NAMES.values())}")


class TSP01BTemperatureSensor(TemperatureSensor):
    """A Thorlabs TSP01 Rev. B USB temperature and humidity logger, through Thorlabs' ``TLTSPB_64.dll``.

    The logger has an internal temperature and humidity sensor and two sockets (TH1, TH2) for external thermistor
    probes. ``channel`` selects which one ``temperature`` reports (``internal``, ``probe1`` or ``probe2``); the
    other readings are extra properties. ``serial_number`` selects the logger (``M01221847``); when omitted the only
    one attached is used.

    Each reading is a new measurement of about 110 ms. ``temperature`` and ``relative_humidity_percent`` stream at
    the normal tier; the per-sensor temperatures stream at the slow tier. A probe reading, and ``temperature`` on a
    probe channel, is None when its socket is empty.

    Offsets and thermistor parameters are stored in the logger: setting them writes its EEPROM, which has a limited
    number of writes, so set them once rather than from a loop.
    """

    def __init__(
        self,
        device_id: str,
        serial_number: str | None = None,
        *,
        channel: str = "internal",
        dll_path: str | os.PathLike[str] | None = None,
        server_path: str | os.PathLike[str] | None = None,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        library: TLTSPB | None = None,
    ) -> None:
        selected = parse_channel(channel)
        super().__init__(device_id=device_id)
        self._lock = RLock()
        self._channel = selected
        lib = library or TLTSPB(dll_path, server_path=server_path)
        self._session: Session = lib.open(serial_number, timeout_s=connect_timeout_s)
        try:
            self._identity: Identity = self._session.identity()
        except Exception:
            self._session.close()
            raise
        i = self._identity
        self.log.info(
            "%s %s (firmware %s, driver %s) open, temperature reads %s",
            i.model, i.serial_number, i.firmware, i.driver, CHANNEL_NAMES[selected],
        )  # fmt: skip

    # ---- contract ----------------------------------------------------------------------------
    @property
    @override
    def temperature(self) -> float | None:
        """The selected channel; None when it is a probe socket with nothing plugged in."""
        return self._probe(self._channel)

    @choice(options=list(CHANNEL_NAMES.values()))
    @stream(label="Channel", desc="Sensor that Temperature reports: the internal sensor or probe socket TH1 / TH2.")
    def channel(self) -> str:
        return CHANNEL_NAMES[self._channel]

    @channel.setter
    def channel(self, value: str) -> None:
        self._channel = parse_channel(value)

    # ---- every reading -----------------------------------------------------------------------
    @property
    @stream("slow", label="Internal Temperature", units="°C")
    def internal_temperature_c(self) -> float:
        """The internal sensor."""
        with self._lock:
            return self._session.temperature_c(Channel.INTERNAL)

    @property
    @stream("slow", label="Probe 1 Temperature", units="°C")
    def probe1_temperature_c(self) -> float | None:
        """Thermistor in socket TH1; None when none is plugged in."""
        return self._probe(Channel.PROBE_1)

    @property
    @stream("slow", label="Probe 2 Temperature", units="°C")
    def probe2_temperature_c(self) -> float | None:
        """Thermistor in socket TH2; None when none is plugged in."""
        return self._probe(Channel.PROBE_2)

    @property
    @stream(label="Relative Humidity", units="%")
    def relative_humidity_percent(self) -> float:
        """From the internal sensor."""
        with self._lock:
            return self._session.humidity_percent()

    @query(label="Read All", desc="Measure every channel and the humidity (about 0.5 s).")
    def read_all(self) -> dict[str, float | None]:
        """Every reading at once. Probes are None when their socket is empty; resistances are the thermistors'."""
        with self._lock:
            readings: dict[str, float | None] = {
                "internal_temperature_c": self._session.temperature_c(Channel.INTERNAL)
            }
            for probe in PROBES:
                name = CHANNEL_NAMES[probe]
                readings[f"{name}_temperature_c"] = t = self._probe(probe)
                readings[f"{name}_resistance_ohm"] = None if t is None else self._session.resistance_ohm(probe)
            readings["relative_humidity_percent"] = self._session.humidity_percent()
            return readings

    # ---- stored settings ---------------------------------------------------------------------
    # Plain properties, not @number: rigup fits a written value to the limits (it clamps an out-of-range value)
    # before the setter runs, which here would write a wrong calibration into the logger. Out of range raises.
    @property
    @stream(
        "slow", label="Temperature Offset", units="K",
        desc="Added to the selected channel's readings, -10 to 10 K; stored in the logger (an EEPROM write).",
    )  # fmt: skip
    def temperature_offset_k(self) -> float:
        with self._lock:
            return self._session.temperature_offset_k(self._channel)

    @temperature_offset_k.setter
    def temperature_offset_k(self, value: float) -> None:
        with self._lock:
            self._session.set_temperature_offset_k(self._channel, value)

    @property
    @stream(
        "slow", label="Humidity Offset", units="%",
        desc="Added to the humidity readings, -10 to 10 %RH; stored in the logger (an EEPROM write).",
    )  # fmt: skip
    def humidity_offset_percent(self) -> float:
        with self._lock:
            return self._session.humidity_offset_percent()

    @humidity_offset_percent.setter
    def humidity_offset_percent(self, value: float) -> None:
        with self._lock:
            self._session.set_humidity_offset_percent(value)

    @property
    @stream("slow", label="Thermistor Parameters", desc="Exponential model (R0, T0, beta) of each probe socket.")
    def thermistor_parameters(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {CHANNEL_NAMES[p]: asdict(self._session.thermistor(p)) for p in PROBES}

    @action(
        label="Set Thermistor Parameters",
        desc="R0 (ohm), T0 (°C) and beta (K) of a probe socket's thermistor; stored in the logger.",
    )
    def set_thermistor_parameters(self, probe: str, r0_ohm: float, t0_c: float, beta_k: float) -> dict[str, float]:
        channel = parse_channel(probe)
        parameters = ThermistorParameters(float(r0_ohm), float(t0_c), float(beta_k))
        with self._lock:
            self._session.set_thermistor(channel, parameters)
            return asdict(self._session.thermistor(channel))

    # ---- identity ----------------------------------------------------------------------------
    @property
    @fact(label="Model")
    def model(self) -> str:
        return self._identity.model

    @property
    @fact(label="Serial Number")
    def serial_number(self) -> str:
        return self._identity.serial_number

    @property
    @fact(label="Firmware Version")
    def firmware_version(self) -> str:
        return self._identity.firmware

    @property
    @fact(label="Driver Version")
    def driver_version(self) -> str:
        return self._identity.driver

    @property
    @fact(label="Manufacturer")
    def manufacturer(self) -> str:
        return self._identity.manufacturer

    @property
    @fact(label="Production Date")
    def production_date(self) -> str:
        return self._identity.production_date

    @property
    @fact(label="Resource")
    def resource(self) -> str:
        return self._session.info.resource

    @override
    def dispose(self) -> None:
        """Close the session; safe to call twice."""
        with self._lock:
            self._session.close()

    # ---- internals ---------------------------------------------------------------------------
    def _probe(self, channel: Channel) -> float | None:
        with self._lock:
            try:
                return self._session.temperature_c(channel)
            except SensorMissingError:
                return None
