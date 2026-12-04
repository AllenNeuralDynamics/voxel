"""Tests against a real Thorlabs TSP01B, through Thorlabs' TLTSPB_64.dll.

    TSP01B_SERIAL=M01221847 pytest -m hardware drivers/tests/test_tsp01b_hardware.py -v

``TSP01B_PROBES`` lists the probe sockets with a thermistor plugged in (default ``probe1``; ``none`` for none);
the others must be empty. Readings must be plausible for a lab (``TSP01B_ROOM_C``, default 10 to 40 °C).

Read-only by default. ``TSP01B_ALLOW_WRITE=1`` also writes an offset and a probe's thermistor parameters and puts
the original values back: each is a write to the logger's EEPROM, which has a limited number of writes.
"""

import math
import os
import time

import pytest
from vxl_drivers.temperature_sensors.tsp01b import TLTSPB, Channel, SensorMissingError, TSP01BTemperatureSensor

SERIAL = os.environ.get("TSP01B_SERIAL")
_probes = os.environ.get("TSP01B_PROBES", "probe1").lower()
PLUGGED = set() if _probes == "none" else {p.strip() for p in _probes.split(",")}
ROOM_C = tuple(float(v) for v in os.environ.get("TSP01B_ROOM_C", "10,40").split(","))
ALLOW_WRITE = os.environ.get("TSP01B_ALLOW_WRITE") == "1"

pytestmark = [pytest.mark.hardware, pytest.mark.skipif(not SERIAL, reason="set TSP01B_SERIAL to run")]


def _plausible(t: float) -> bool:
    return ROOM_C[0] <= t <= ROOM_C[1]


def test_open_close_reopen():
    """Runs first: a cold open starts the server (about 2.3 s); reopening within its 3 s linger reuses it."""
    t0 = time.perf_counter()
    s = TSP01BTemperatureSensor("tsp", SERIAL)
    cold = time.perf_counter() - t0
    temperature = s.temperature
    assert temperature is not None
    assert _plausible(temperature)
    s.dispose()
    s.dispose()
    t0 = time.perf_counter()
    s = TSP01BTemperatureSensor("tsp", SERIAL)
    warm = time.perf_counter() - t0
    s.dispose()
    print(f"open: cold {cold:.2f} s, warm {warm:.2f} s")
    assert warm < 1.0


@pytest.fixture(scope="module")
def sensor():
    s = TSP01BTemperatureSensor("tsp", SERIAL)
    yield s
    s.dispose()


def test_discovery_and_identity(sensor):
    found = {d.serial_number: d for d in TLTSPB().devices()}
    assert SERIAL in found
    assert found[SERIAL].model == "TSP01B"
    assert sensor.serial_number == SERIAL
    assert sensor.model == "TSP01B"
    assert sensor.manufacturer == "Thorlabs"
    assert sensor.resource == found[SERIAL].resource == f"4883_33018_{SERIAL}"
    assert sensor.driver_version
    assert sensor.firmware_version
    print(sensor.model, sensor.serial_number, sensor.firmware_version, sensor.driver_version, sensor.production_date)


def test_internal_readings(sensor):
    t, rh = sensor.internal_temperature_c, sensor.relative_humidity_percent
    assert _plausible(t), t
    assert 0 < rh < 100, rh
    sensor.channel = "internal"
    temperature = sensor.temperature
    assert temperature is not None
    assert abs(temperature - t) < 1.0
    print(f"internal {t:.2f} °C, {rh:.1f} %RH")


def test_probes(sensor):
    for channel, name, prop in ((Channel.PROBE_1, "probe1", "probe1_temperature_c"),
                                (Channel.PROBE_2, "probe2", "probe2_temperature_c")):  # fmt: skip
        value = getattr(sensor, prop)
        if name in PLUGGED:
            assert value is not None, f"{name}: no thermistor detected"
            assert _plausible(value), value
            sensor.channel = name
            temperature = sensor.temperature
            assert temperature is not None
            assert abs(temperature - value) < 1.0
        else:
            assert value is None, f"{name}: expected an empty socket, read {value}"
            sensor.channel = name
            assert sensor.temperature is None
            with pytest.raises(SensorMissingError):
                sensor._session.temperature_c(channel)
        low, high = sensor._session.temperature_limits_c(channel)
        assert low < high
    sensor.channel = "internal"


def test_read_all_and_timing(sensor):
    t0 = time.perf_counter()
    readings = sensor.read_all()
    elapsed = time.perf_counter() - t0
    print(readings, f"{elapsed:.2f} s")
    assert set(readings) == {
        "internal_temperature_c", "relative_humidity_percent",
        "probe1_temperature_c", "probe1_resistance_ohm", "probe2_temperature_c", "probe2_resistance_ohm",
    }  # fmt: skip
    for probe in ("probe1", "probe2"):
        r = readings[f"{probe}_resistance_ohm"]
        assert (r is not None and r > 0) == (probe in PLUGGED)
    t0 = time.perf_counter()
    for _ in range(5):
        _ = sensor.internal_temperature_c
    per_reading = (time.perf_counter() - t0) / 5
    print(f"one reading {per_reading * 1000:.0f} ms")
    assert per_reading < 0.5  # measured about 110 ms


def test_stored_settings_readable(sensor):
    sensor.channel = "internal"
    assert -10 <= sensor.temperature_offset_k <= 10
    assert -10 <= sensor.humidity_offset_percent <= 10
    for params in sensor.thermistor_parameters.values():
        assert params["r0_ohm"] > 0
        assert params["beta_k"] > 0
    with pytest.raises(ValueError, match="outside"):
        sensor.temperature_offset_k = 10.5  # refused before the logger is touched
    with pytest.raises(ValueError, match="outside"):
        sensor.humidity_offset_percent = math.nan


@pytest.mark.skipif(not ALLOW_WRITE, reason="set TSP01B_ALLOW_WRITE=1 to write the logger's EEPROM")
def test_write_and_restore_settings(sensor):
    probe = "probe2" if "probe2" not in PLUGGED else "probe1"
    sensor.channel = probe
    offset = float(sensor.temperature_offset_k)
    thermistor = sensor.thermistor_parameters[probe]
    try:
        sensor.temperature_offset_k = offset + 0.5
        assert abs(sensor.temperature_offset_k - (offset + 0.5)) < 1e-3
        changed = sensor.set_thermistor_parameters(probe, 5000, 25, 3500)
        assert changed == pytest.approx({"r0_ohm": 5000, "t0_c": 25, "beta_k": 3500})
    finally:
        sensor.temperature_offset_k = offset
        sensor.set_thermistor_parameters(probe, **thermistor)
    assert abs(sensor.temperature_offset_k - offset) < 1e-3
    assert sensor.thermistor_parameters[probe] == pytest.approx(thermistor)
    sensor.channel = "internal"
