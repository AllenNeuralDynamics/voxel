"""Tests against a real Banner TL50 Pro with USB, through Banner's library.

    TL50_PORT=COM12 TL50_DLL=C:/path/to/Tl50UsbLibraryx64.dll pytest -m hardware drivers/tests/test_tl50_hardware.py -v

``TL50_SEGMENTS`` (default 1) is the tower's segment count. The light shows each state for ``TL50_SHOW_S`` (default
0.3 s) and is left off. Nothing can be read back from the light, so these tests check that every command is
acknowledged; what the light shows is for a person watching. They never write the custom color, intensity or speed
(the light keeps those through power cycles and they cannot be read back to restore), and never sound the audible:
it is only ever set off.
"""

import os
import time

import pytest
from vxl_drivers.indicator_lights.tl50 import TL50IndicatorLight
from vxl_drivers.indicator_lights.tl50.sdk import Animation, Color

PORT = os.environ.get("TL50_PORT")
SEGMENTS = int(os.environ.get("TL50_SEGMENTS", "1"))
SHOW_S = float(os.environ.get("TL50_SHOW_S", "0.3"))

pytestmark = [pytest.mark.hardware, pytest.mark.skipif(not PORT, reason="set TL50_PORT (and TL50_DLL) to run")]


@pytest.fixture(scope="module")
def light():
    lt = TL50IndicatorLight("tower", PORT, segments=SEGMENTS)
    yield lt
    lt.dispose()


def test_open_close_reopen():
    """Runs first, before the module fixture holds the library's one connection."""
    for _ in range(3):
        lt = TL50IndicatorLight("tower", PORT, segments=SEGMENTS)
        assert lt.port == f"COM{str(PORT).upper().removeprefix('COM')}"
        lt.dispose()
        lt.dispose()


def test_identity(light):
    assert light.library_version == "1.0"
    assert light.animation == "off"


@pytest.mark.usefixtures("light")
def test_second_connection_refused():
    with pytest.raises(RuntimeError, match="already has a connection"):
        TL50IndicatorLight("other", PORT)


def test_every_color(light):
    for color in Color:
        if color in (Color.CUSTOM_1, Color.CUSTOM_2):
            continue
        light.set_solid(color.name)
        time.sleep(SHOW_S)
    light.off()


def test_every_animation(light):
    light.color, light.color2 = "red", "blue"
    t = time.perf_counter()
    for animation in Animation:
        light.animation = animation.name.lower().replace("_", " ")  # the property takes its listed names
        time.sleep(SHOW_S * 3)
    per_command = (time.perf_counter() - t - SHOW_S * 3 * len(Animation)) / len(Animation)
    assert per_command < 1.0  # measured ~0.19 s
    light.animation = "off"


def test_intensities_speeds_patterns_directions(light):
    light.set_solid("white")
    for intensity in ("low", "medium", "high"):
        light.intensity = intensity
        time.sleep(SHOW_S)
    light.animation = "flash"
    for speed in ("slow", "standard", "fast"):
        light.speed = speed
        time.sleep(SHOW_S * 2)
    for pattern in ("strobe", "three pulse", "sos", "random", "normal"):
        light.flash_pattern = pattern
        time.sleep(SHOW_S * 2)
    light.animation = "chase"
    for direction in ("counterclockwise", "clockwise"):
        light.direction = direction
        time.sleep(SHOW_S * 2)
    light.off()
    assert light.segment_states[0]["direction"] == "clockwise"


def test_each_segment(light):
    for s in range(SEGMENTS):
        light.set_solid("green", segment=s)
        time.sleep(SHOW_S)
        light.off(s)
    light.set_segment(SEGMENTS - 1, "half half rotate", "amber", color2="cyan", speed="fast")
    time.sleep(SHOW_S * 3)
    light.all_off()


def test_audible_off_acknowledged(light):
    light.audible = "off"
    assert light.audible == "off"
