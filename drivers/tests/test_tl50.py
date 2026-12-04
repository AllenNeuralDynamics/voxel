"""Hardware-free tests for the Banner TL50 driver (indicator_lights/tl50) against the fake library in conftest.py."""

import time
from typing import cast

import pytest
from rigup.interface import describe_properties, operations_of
from vxl_drivers.indicator_lights.tl50 import TL50Error, TL50IndicatorLight, TL50Library
from vxl_drivers.indicator_lights.tl50 import sdk as tl50_sdk
from vxl_drivers.indicator_lights.tl50.sdk import Animation, Audible, Color, Intensity, find_dll

from vxl.cli.devices.session import Session, load_configs

OFF = "off"


@pytest.fixture(autouse=True)
def _one_connection():
    yield
    TL50Library._open = None  # a failed test must not leave the process-wide connection taken


@pytest.fixture
def dll(tl50_dll):
    return tl50_dll


@pytest.fixture
def light(dll):
    lt = TL50IndicatorLight("tower", "COM12", library=TL50Library(lib=dll))
    yield lt
    lt.dispose()


def tower(dll, segments):
    return TL50IndicatorLight("tower", 12, segments=segments, library=TL50Library(lib=dll))


# ---- library layer ---------------------------------------------------------------------------
def test_library_checks_values_the_light_would_accept(dll):
    lib = TL50Library(lib=dll)
    assert lib.version == "1.0"
    assert lib.connect(12) == 12
    assert lib.connected
    with pytest.raises(ValueError, match="99 is not a valid Color"):
        lib.set_segment_solid(0, cast("Color", 99))
    with pytest.raises(ValueError, match="9 is not a valid Animation"):
        lib.set_segment(0, cast("Animation", 9), Color.RED)
    with pytest.raises(ValueError, match=r"outside 0..9"):
        lib.set_segment_off(10)
    with pytest.raises(ValueError, match=r"0..255"):
        lib.set_custom_color(1, 256, 0, 0)
    with pytest.raises(ValueError, match="1 or 2"):
        lib.set_custom_color(3, 0, 0, 0)
    with pytest.raises(ValueError, match=r"0..100"):
        lib.set_custom_intensity(101)
    with pytest.raises(ValueError, match=r"5..200"):
        lib.set_custom_speed(4)
    assert not [c for c in dll.calls if c[0] != "InitByPort"]  # none of them reached the library
    lib.disconnect()
    assert not lib.connected
    lib.disconnect()  # idempotent


def test_library_return_codes_raise(dll):
    lib = TL50Library(lib=dll)
    with pytest.raises(TL50Error, match="not connected") as e:
        lib._call("SetSegmentOff", 0)
    assert e.value.code == -7
    with pytest.raises(TL50Error, match="port not found"):
        lib.connect(5, timeout_s=0)
    lib.connect(12)
    dll.fail_next = -6
    with pytest.raises(TL50Error, match="declined") as e:
        lib.set_segment_solid(0, Color.RED)
    assert e.value.code == -6
    dll.fail_next = -42
    with pytest.raises(TL50Error, match="unknown return value"):
        lib.set_audible(Audible.OFF)
    lib.disconnect()


def test_connect_waits_for_the_port_after_a_close(dll, monkeypatch):
    """After Deinit the port refuses to open for ~5 s (measured); connect retries until its timeout."""
    monkeypatch.setattr(tl50_sdk, "CONNECT_RETRY_S", 0.001)
    original, refusals = dll.InitByPort, iter([-2, -2, -1])
    monkeypatch.setattr(dll, "InitByPort", lambda port: next(refusals, None) or original(port))
    assert TL50Library(lib=dll).connect(12) == 12
    TL50Library(lib=dll).disconnect()
    TL50Library._open = None
    monkeypatch.setattr(dll, "InitByPort", lambda _port: -2)
    with pytest.raises(TL50Error, match="could not be opened"):
        TL50Library(lib=dll).connect(12, timeout_s=0.01)
    monkeypatch.setattr(dll, "InitByPort", lambda _port: -4)  # other failures are not retried
    t = time.perf_counter()
    with pytest.raises(TL50Error, match="read"):
        TL50Library(lib=dll).connect(12)
    assert time.perf_counter() - t < 1


def test_one_connection_per_process(dll):
    a = TL50Library(lib=dll)
    a.connect(12)
    with pytest.raises(RuntimeError, match="already has a connection"):
        TL50Library(lib=dll).connect(12)
    a.disconnect()
    b = TL50Library(lib=dll)
    assert b.connect() == 12  # Init: the library picks the port
    b.disconnect()


def test_find_dll(tmp_path, monkeypatch):
    f = tmp_path / "Tl50UsbLibraryx64.dll"
    f.write_bytes(b"")
    assert find_dll(f) == str(f)
    monkeypatch.setenv("TL50_DLL", str(f))
    assert find_dll() == str(f)
    with pytest.raises(FileNotFoundError, match="not found at"):
        find_dll(tmp_path / "missing.dll")
    monkeypatch.delenv("TL50_DLL")
    monkeypatch.setattr(tl50_sdk.ctypes.util, "find_library", lambda _name: None)
    monkeypatch.setattr(tl50_sdk.platform, "system", lambda: "Windows")
    with pytest.raises(FileNotFoundError, match="set TL50_DLL"):
        find_dll()
    monkeypatch.setattr(tl50_sdk.platform, "system", lambda: "Linux")
    with pytest.raises(OSError, match="Windows-only"):
        find_dll()


# ---- device ----------------------------------------------------------------------------------
def test_open_switches_everything_off(light, dll):
    assert dll.connected == 12
    assert dll.segments == {0: OFF}
    assert dll.audible == Audible.OFF
    assert light.port == "COM12"
    assert light.segments == 1
    assert light.library_version == "1.0"
    assert light.animation == "off"
    assert light.audible == "off"
    assert light.custom_values == {"color 1": None, "color 2": None, "intensity_percent": None, "speed_hz": None}


@pytest.mark.parametrize(("port", "expected"), [("COM12", 12), ("com12", 12), ("12", 12), (12, 12), (None, 12)])
def test_port_forms(dll, port, expected):
    lt = TL50IndicatorLight("t", port, library=TL50Library(lib=dll))
    assert lt.port == f"COM{expected}"
    lt.dispose()


@pytest.mark.parametrize(("port", "segments", "match"), [("/dev/ttyUSB0", 1, "COM port"), (12, 0, "1..10")])
def test_bad_arguments_open_nothing(dll, port, segments, match):
    with pytest.raises(ValueError, match=match):
        TL50IndicatorLight("t", port, segments=segments, library=TL50Library(lib=dll))
    assert not dll.calls


def test_failed_initial_off_releases_the_port(dll):
    dll.fail_next = -3
    with pytest.raises(TL50Error):
        tower(dll, 1)
    assert dll.connected is None
    assert TL50Library._open is None


def test_segment_properties_resend_the_whole_state(light, dll):
    light.color = "red"  # still off: stored and the segment stays off
    assert dll.segments[0] == OFF
    light.animation = "steady"
    assert dll.segments[0] == (Animation.STEADY, Color.RED, 0, 0, 0, Color.GREEN, 0, 1)
    light.animation = "two color flash"
    light.color2 = "blue"
    light.intensity = "low"
    light.speed = "fast"
    light.flash_pattern = "sos"
    light.intensity2 = "medium"
    light.direction = "counterclockwise"
    assert dll.segments[0] == (3, Color.RED, Intensity.LOW, 1, 3, Color.BLUE, Intensity.MEDIUM, 0)
    assert light.segment_states[0] == {
        "animation": "two color flash",
        "color": "red",
        "intensity": "low",
        "speed": "fast",
        "flash_pattern": "sos",
        "color2": "blue",
        "intensity2": "medium",
        "direction": "counterclockwise",
    }
    light.animation = "off"
    assert dll.segments[0] == OFF
    assert light.color == "red"  # the rest of the state is kept for the next animation


def test_failed_write_keeps_the_cache(light, dll):
    light.set_solid("green")
    dll.fail_next = -3
    with pytest.raises(TL50Error, match="write"):
        light.color = "red"
    assert light.color == "green"


def test_names_are_forgiving_and_checked(light, dll):
    light.set_segment(0, "STEADY", "lime-green", "Medium")
    assert dll.segments[0][:3] == (Animation.STEADY, Color.LIME_GREEN, Intensity.MEDIUM)
    with pytest.raises(ValueError, match="not a Color: one of green, red"):
        light.set_solid("purple")
    with pytest.raises(ValueError, match=r"outside 0..0"):
        light.set_solid("red", segment=1)


def test_multi_segment_tower(dll):
    lt = tower(dll, 3)
    assert dll.segments == dict.fromkeys(range(3), OFF)
    lt.set_solid("amber")
    assert all(dll.segments[s] == (1, Color.AMBER, 0, 0, 0, 0, 0, 1) for s in range(3))
    lt.selected_segment = 2
    lt.animation = "chase"
    assert dll.segments[2][0] == Animation.CHASE
    assert dll.segments[0][0] == Animation.STEADY
    lt.selected_segment = 3  # rigup clamps a numeric property to its range
    assert lt.selected_segment == 2
    lt.set_flash("red", segment=1, speed="slow", flash_pattern="strobe")
    assert dll.segments[1] == (Animation.FLASH, Color.RED, 0, 2, 1, 0, 0, 1)
    lt.off(1)
    assert dll.segments[1] == OFF
    assert lt.segment_states[2]["animation"] == "chase"
    lt.dispose()
    assert dll.segments == dict.fromkeys(range(3), OFF)


def test_audible_and_custom_values(light, dll):
    light.audible = "pulsed"
    assert dll.audible == Audible.PULSED
    light.set_custom_color(1, 255, 64, 0)
    light.set_custom_color(2, 0, 0, 255)
    light.set_custom_intensity(40)
    light.set_custom_speed_hz(2.5)
    assert dll.custom == {"color1": (255, 64, 0), "color2": (0, 0, 255), "intensity": 40, "speed": 25}
    assert light.custom_values == {"color 1": (255, 64, 0), "color 2": (0, 0, 255), "intensity_percent": 40,
                                   "speed_hz": 2.5}  # fmt: skip
    light.set_segment(0, "steady", "custom 1", "custom")
    assert dll.segments[0][:3] == (Animation.STEADY, Color.CUSTOM_1, Intensity.CUSTOM)
    with pytest.raises(ValueError, match=r"5..200"):
        light.set_custom_speed_hz(30)
    assert light.custom_values["speed_hz"] == 2.5


def test_dispose_switches_off_and_releases(dll):
    lt = tower(dll, 2)
    lt.set_solid("red")
    lt.audible = "steady"
    lt.dispose()
    assert dll.segments == {0: OFF, 1: OFF}
    assert dll.audible == Audible.OFF
    assert dll.connected is None
    lt.dispose()  # idempotent
    with pytest.raises(TL50Error, match="not connected"):
        lt.set_solid("red")
    again = tower(dll, 1)  # the connection is free again
    again.dispose()


def test_dispose_releases_even_when_off_fails(light, dll):
    dll.fail_next = -3
    light.dispose()
    assert dll.connected is None


def test_interface(light):
    assert light.kind == "indicator_light"
    props = describe_properties(light)
    assert {"animation", "color", "audible", "segment_states", "selected_segment", "port"} <= set(props)
    for name in props:
        getattr(light, name)
    assert {n for n, p in props.items() if p.stream is None} == {"segments", "port", "library_version", "model"}
    assert {n for n, p in props.items() if p.access == "rw"} == {
        "selected_segment", "animation", "color", "intensity", "speed", "flash_pattern", "color2", "intensity2",
        "direction", "audible",
    }  # fmt: skip
    assert set(light.color.options) == {
        "green", "red", "orange", "amber", "yellow", "lime green", "spring green", "cyan", "sky blue", "blue",
        "violet", "magenta", "rose", "white", "custom 1", "custom 2",
    }  # fmt: skip
    assert light.selected_segment.maximum == 0
    intents = {name: op.info.intent for name, op in operations_of(TL50IndicatorLight).items()}
    assert intents == dict.fromkeys(
        ["set_segment", "set_solid", "set_flash", "off", "all_off", "set_custom_color", "set_custom_intensity",
         "set_custom_speed_hz"],
        "action",
    )  # fmt: skip


def test_choice_properties_take_only_their_names(light):
    with pytest.raises(ValueError, match="cannot be 'STEADY'"):
        light.animation = "STEADY"  # the commands are forgiving; the properties take an option as it is listed
    assert light.animation == "off"


def test_built_from_rig_config(dll, tmp_path, monkeypatch):
    fake_path = tmp_path / "Tl50UsbLibraryx64.dll"
    fake_path.write_bytes(b"")
    monkeypatch.setattr(tl50_sdk, "load_library", lambda _path: dll)
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        f"""
devices:
  status_light:
    target: vxl_drivers.indicator_lights.tl50.TL50IndicatorLight
    init: {{port: COM12, segments: 2, dll_path: '{fake_path.as_posix()}'}}
"""
    )
    session = Session(load_configs(rig))
    _built, errors = session.open("status_light")
    assert not errors, errors
    controller = session.controllers["status_light"]
    result = session.run(controller.execute("set_solid", color="green"))
    assert result.error is None, result.error
    assert dll.segments[1][:2] == (Animation.STEADY, Color.GREEN)
    assert session.close() == {}
    assert dll.segments == {0: OFF, 1: OFF}
    assert dll.connected is None
