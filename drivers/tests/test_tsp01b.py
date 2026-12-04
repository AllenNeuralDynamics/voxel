"""Hardware-free tests for the Thorlabs TSP01B driver (temperature_sensors/tsp01b) against tsp01b_fake.py."""

import math
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from rigup.config import DeviceConfig
from rigup.device import DeviceHandle
from rigup.interface import describe_properties, operations_of
from rigup.node import LocalNode
from tsp01b_fake import ERR_COMM_SERVER, ERR_SYSTEM, FakeServer, FakeTLTSPB
from vxl_drivers.temperature_sensors.tsp01b import (
    TLTSPB,
    Channel,
    SensorMissingError,
    TSP01BError,
    TSP01BTemperatureSensor,
)
from vxl_drivers.temperature_sensors.tsp01b import sdk as tsp_sdk
from vxl_drivers.temperature_sensors.tsp01b.sensor import parse_channel

from vxl.cli.devices.session import Session, load_configs
from vxl.devices.base import DeviceType
from vxl.devices.temperature_sensor import TemperatureSensor

RESOURCE = "4883_33018_M01221847"


@pytest.fixture
def sensor(tsp_lib):
    s = TSP01BTemperatureSensor("tsp", library=tsp_lib)
    yield s
    s.dispose()


# ---- library layer ---------------------------------------------------------------------------
def test_devices_and_find(tsp_dll, tsp_lib):
    (d,) = tsp_lib.devices()
    assert (d.resource, d.model, d.serial_number, d.manufacturer) == (RESOURCE, "TSP01B", "M01221847", "Thorlabs")
    assert tsp_lib.find("M01221847") == tsp_lib.find() == d
    with pytest.raises(ValueError, match="No TSP01B with serial number 'M0'; attached: M01221847"):
        tsp_lib.find("M0")
    tsp_dll.serials = ("M01221847", "M02")
    with pytest.raises(ValueError, match="2 TSP01B devices attached"):
        tsp_lib.find()
    tsp_dll.serials = ()
    with pytest.raises(ValueError, match="0 TSP01B devices attached"):
        tsp_lib.find()


def test_open_starts_the_server_before_init(tsp_dll, tsp_lib):
    session = tsp_lib.open()
    assert tsp_dll.server.launches == [["thorFrameServer.exe", RESOURCE, RESOURCE, "NULL", "NULL"]]
    assert tsp_dll.calls == ["init"]  # one init, after the pipe was up: no lost race
    assert session.is_open
    session.close()
    session.close()
    assert not session.is_open
    assert tsp_dll.calls == ["init", "close"]


def test_open_without_the_workaround_loses_the_race(tsp_dll):
    """What TLTSPB_init does alone on the test PC: the server is not listening yet, so init fails."""
    with pytest.raises(TSP01BError, match="communication server"):
        TLTSPB(lib=tsp_dll, pipe_up=lambda _r: True, launch=tsp_dll.server.launch).open()
    assert tsp_dll.calls == ["init", "close", "init", "close"]  # retried once; each failed slot freed


def test_open_reuses_a_running_server(tsp_dll, tsp_lib):
    tsp_dll.server.up = True
    tsp_lib.open().close()
    assert tsp_dll.server.launches == []


def test_open_retries_once_when_the_server_is_shutting_down(tsp_dll, tsp_lib):
    tsp_dll.server.up = True
    tsp_dll.init_failures = [ERR_COMM_SERVER]
    session = tsp_lib.open()
    assert tsp_dll.calls == ["init", "close", "init"]
    assert session.is_open
    tsp_dll.init_failures = [ERR_COMM_SERVER, ERR_COMM_SERVER]
    with pytest.raises(TSP01BError, match=r"communication server\. \(0xBFFC04FF\)") as e:
        tsp_lib.open()
    assert e.value.status == 0xBFFC04FF


def test_open_does_not_retry_other_errors(tsp_dll, tsp_lib):
    tsp_dll.init_failures = [ERR_SYSTEM]
    with pytest.raises(TSP01BError, match="system error"):
        tsp_lib.open()
    assert tsp_dll.calls == ["init", "close"]


def test_server_failures(tsp_dll):
    tsp_dll.server = FakeServer(exit_code=3)
    lib = TLTSPB(lib=tsp_dll, pipe_up=tsp_dll.server.pipe_up, launch=tsp_dll.server.launch)
    with pytest.raises(TSP01BError, match="thorFrameServer exited with code 3"):
        lib.open()
    tsp_dll.server = FakeServer(startup_checks=10**9)
    lib = TLTSPB(lib=tsp_dll, pipe_up=tsp_dll.server.pipe_up, launch=tsp_dll.server.launch)
    with pytest.raises(TSP01BError, match="timed out waiting for thorFrameServer"):
        lib.open(timeout_s=0.05)
    assert "init" not in tsp_dll.calls


def test_find_dll_and_server(tmp_path, monkeypatch):
    dll = tmp_path / "TLTSPB_64.dll"
    dll.write_bytes(b"")
    assert tsp_sdk.find_dll(dll) == str(dll)
    monkeypatch.setenv("TSP01B_DLL", str(dll))
    assert tsp_sdk.find_dll() == str(dll)
    with pytest.raises(FileNotFoundError, match="not found at"):
        tsp_sdk.find_dll(tmp_path / "missing.dll")
    monkeypatch.delenv("TSP01B_DLL")
    monkeypatch.setattr(tsp_sdk, "DEFAULT_DLL", tmp_path / "absent.dll")
    monkeypatch.setattr(tsp_sdk.ctypes.util, "find_library", lambda _name: None)
    monkeypatch.setattr(tsp_sdk.platform, "system", lambda: "Windows")
    with pytest.raises(FileNotFoundError, match="install Thorlabs' TSP01 software"):
        tsp_sdk.find_dll()

    server = tmp_path / "Thorlabs" / "ThorFrame" / "thorFrameServer.exe"
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    monkeypatch.delenv("TSP01B_SERVER", raising=False)
    assert tsp_sdk.find_server() is None  # not installed: TLTSPB_init is left to start it
    server.parent.mkdir(parents=True)
    server.write_bytes(b"")
    assert tsp_sdk.find_server() == server
    with pytest.raises(FileNotFoundError):
        tsp_sdk.find_server(tmp_path / "nope.exe")


def test_session_errors(tsp_dll, tsp_lib):
    session = tsp_lib.open()
    with pytest.raises(SensorMissingError, match="not connected") as e:
        session.temperature_c(Channel.PROBE_2)
    assert e.value.status == 0xBFFC08FB
    with pytest.raises(ValueError, match="14 is not a valid Channel"):
        session.temperature_c(14)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValueError, match="not a probe channel"):
        session.thermistor(Channel.INTERNAL)
    tsp_dll.temperatures[11] = math.nan
    with pytest.raises(TSP01BError, match="non-finite"):
        session.temperature_c(Channel.INTERNAL)
    session.close()
    with pytest.raises(RuntimeError, match="closed"):
        session.humidity_percent()


# ---- device ----------------------------------------------------------------------------------
def test_identity_and_readings(sensor, tsp_dll):
    assert issubclass(TSP01BTemperatureSensor, TemperatureSensor)
    assert sensor.kind == DeviceType.TEMPERATURE_SENSOR == "temperature_sensor"
    assert (sensor.model, sensor.serial_number, sensor.manufacturer) == ("TSP01B", "M01221847", "Thorlabs")
    assert (sensor.firmware_version, sensor.driver_version) == ("1.0.0", "1.0.262")
    assert sensor.production_date == "21.11.2024 09:07"
    assert sensor.resource == RESOURCE
    assert sensor.channel == "internal"
    assert sensor.temperature == sensor.internal_temperature_c == 22.5
    assert sensor.probe1_temperature_c == 21.4
    assert sensor.probe2_temperature_c is None  # empty socket
    assert sensor.relative_humidity_percent == 31.6
    tsp_dll.measurements = 0
    assert sensor.read_all() == {
        "internal_temperature_c": 22.5,
        "probe1_temperature_c": 21.4,
        "probe1_resistance_ohm": 11782.8,
        "probe2_temperature_c": None,
        "probe2_resistance_ohm": None,
        "relative_humidity_percent": 31.6,
    }
    assert tsp_dll.measurements == 4  # resistance is read back, not measured again


def test_channel_selection(sensor, tsp_lib):
    sensor.channel = "probe1"
    assert sensor.temperature == 21.4
    sensor.channel = "probe2"
    assert sensor.temperature is None  # empty socket
    for outside in ("TH2", "probe3"):  # aliases are for init; rigup's choice setter takes only its options
        with pytest.raises(ValueError, match="cannot be"):
            sensor.channel = outside
    assert sensor.channel == "probe2"
    assert [parse_channel(n) for n in ("internal", "Main", "probe 1", "PROBE_2", 12)] == [
        Channel.INTERNAL, Channel.INTERNAL, Channel.PROBE_1, Channel.PROBE_2, Channel.PROBE_1,
    ]  # fmt: skip
    with pytest.raises(ValueError, match="not a TSP01B channel"):
        TSP01BTemperatureSensor("bad", channel="outside", library=tsp_lib)


def test_offsets(sensor, tsp_dll):
    assert sensor.temperature_offset_k == 0.235
    assert sensor.humidity_offset_percent == 0.813
    sensor.temperature_offset_k = -0.5
    sensor.channel = "probe1"
    sensor.temperature_offset_k = 1.25
    sensor.humidity_offset_percent = 2.0
    assert tsp_dll.writes == [("offset", 11, -0.5), ("offset", 12, 1.25), ("humidity offset", 2.0)]
    for bad in (10.5, -11, math.nan):
        with pytest.raises(ValueError, match="outside -10 to 10"):
            sensor.temperature_offset_k = bad
        with pytest.raises(ValueError, match="outside -10 to 10"):
            sensor.humidity_offset_percent = bad
    assert len(tsp_dll.writes) == 3  # refused values never reach the logger


def test_thermistor_parameters(sensor, tsp_dll):
    default = {"r0_ohm": 10000.0, "t0_c": 25.0, "beta_k": 3988.0}
    assert sensor.thermistor_parameters == {"probe1": default, "probe2": default}
    new = sensor.set_thermistor_parameters("probe2", 5000, 25, 3500)
    assert new == {"r0_ohm": 5000.0, "t0_c": 25.0, "beta_k": 3500.0}
    assert tsp_dll.writes == [("thermistor", 13, 5000.0, 25.0, 3500.0)]
    with pytest.raises(ValueError, match=r"beta 20000\.0 K outside 1000 to 10000 K"):
        sensor.set_thermistor_parameters("probe1", 10000, 25, 20000)
    with pytest.raises(ValueError, match=r"R0 10\.0 ohm outside 50 to 250000"):
        sensor.set_thermistor_parameters("probe1", 10, 25, 3988)
    with pytest.raises(ValueError, match="not a probe channel"):
        sensor.set_thermistor_parameters("internal", 10000, 25, 3988)
    assert len(tsp_dll.writes) == 1


def test_close(tsp_dll, tsp_lib):
    s = TSP01BTemperatureSensor("tsp", "M01221847", library=tsp_lib)
    assert tsp_dll.open_handles
    s.dispose()
    s.dispose()
    assert not tsp_dll.open_handles
    with pytest.raises(RuntimeError, match="closed"):
        _ = s.temperature


def test_open_failure_closes_the_session(tsp_dll, tsp_lib, monkeypatch):
    monkeypatch.setattr(tsp_dll, "TLTSPB_getProductionDate", lambda *_a: ERR_SYSTEM)
    with pytest.raises(TSP01BError, match="getProductionDate"):
        TSP01BTemperatureSensor("tsp", library=tsp_lib)
    assert not tsp_dll.open_handles


def test_rigup_interface(sensor):
    props = describe_properties(sensor)
    tiers = {name: info.stream for name, info in props.items()}
    # About 220 ms of each 1 s normal cycle, and 330 ms of each 10 s slow cycle, is spent measuring.
    assert {name for name, tier in tiers.items() if tier == "normal"} == {
        "temperature", "relative_humidity_percent", "channel",
    }  # fmt: skip
    assert {name for name, tier in tiers.items() if tier is None} == {
        "model", "serial_number", "firmware_version", "driver_version", "manufacturer", "production_date", "resource",
    }  # fmt: skip
    assert props["temperature"].units == "°C"
    assert props["temperature_offset_k"].access == "rw"
    expected = {"probe1_temperature_c", "temperature_offset_k", "humidity_offset_percent", "thermistor_parameters"}
    assert expected <= {name for name, tier in tiers.items() if tier == "slow"}
    operations = operations_of(type(sensor))
    assert {name: operations[name].info.intent for name in ("read_all", "set_thermistor_parameters")} == {
        "read_all": "query",
        "set_thermistor_parameters": "action",
    }
    for name in props:
        getattr(sensor, name)


@pytest.fixture
def patched_sdk(tsp_dll, tmp_path, monkeypatch) -> tuple[str, str]:
    """Make the driver's own library loading find the fake library and server; return their paths."""
    dll, server = tmp_path / "TLTSPB_64.dll", tmp_path / "thorFrameServer.exe"
    dll.write_bytes(b"")
    server.write_bytes(b"")
    monkeypatch.setattr(tsp_sdk, "load_library", lambda _path: tsp_dll)
    monkeypatch.setattr(tsp_sdk, "_pipe_up", tsp_dll.server.pipe_up)
    monkeypatch.setattr(tsp_sdk, "_launch", tsp_dll.server.launch)
    return dll.as_posix(), server.as_posix()


@pytest.fixture
async def handle(patched_sdk) -> AsyncIterator[DeviceHandle]:
    dll, server = patched_sdk
    node = LocalNode(node_id="test")
    target = "vxl_drivers.temperature_sensors.tsp01b.TSP01BTemperatureSensor"
    config = DeviceConfig(target=target, init={"channel": "probe2", "dll_path": dll, "server_path": server})
    handles, errors = await node.build_devices({"tsp": config})
    assert errors == {}
    yield handles["tsp"]
    await node.close()


async def test_through_a_rig_node(handle: DeviceHandle, tsp_dll: FakeTLTSPB) -> None:
    interface = await handle.interface()
    assert interface.kind == "temperature_sensor"
    assert await handle.props.get_value("temperature") is None  # an empty socket still builds
    (await handle.props.set(channel="probe1")).unwrap()
    assert await handle.props.get_value("temperature") == 21.4
    assert "channel" in (await handle.props.set(channel="TH1")).errors  # refused by the choice; the channel stays
    assert await handle.props.get_value("channel") == "probe1"
    readings = await handle.call("read_all")
    assert readings["probe2_temperature_c"] is None
    assert await handle.call("set_thermistor_parameters", probe="probe2", r0_ohm=5000, t0_c=25, beta_k=3500) == {
        "r0_ohm": 5000.0,
        "t0_c": 25.0,
        "beta_k": 3500.0,
    }
    assert tsp_dll.writes == [("thermistor", 13, 5000.0, 25.0, 3500.0)]


def test_built_from_rig_config(tsp_dll, patched_sdk, tmp_path):
    dll, server = patched_sdk
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        f"""
devices:
  enclosure_temperature:
    target: vxl_drivers.temperature_sensors.tsp01b.TSP01BTemperatureSensor
    init:
      serial_number: M01221847
      channel: probe1
      dll_path: '{dll}'
      server_path: '{server}'
"""
    )
    session = Session(load_configs(rig))
    _built, errors = session.open("enclosure_temperature")
    assert not errors, errors
    device = session.devices["enclosure_temperature"]
    assert isinstance(device, TSP01BTemperatureSensor)
    controller = session.controllers["enclosure_temperature"]  # the device now runs on its controller's thread
    assert session.run(controller.get_props("temperature")).unwrap()["temperature"].value == 21.4
    assert tsp_dll.server.launches[0][0] == str(Path(server))
    assert session.close() == {}
    assert not tsp_dll.open_handles
