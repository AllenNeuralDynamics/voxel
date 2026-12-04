"""Tests against a real DC4100 / DC4104. Skipped unless DC4100_PORT names it (a port such as COM13, or its serial
number)::

    DC4100_PORT=COM13 pytest -m hardware drivers/tests/test_dc4100_hardware.py -v

Every setting is read before the run and restored afterwards. Channels 2 and 3 (DC4100_CHANNELS="2,3") are
switched on, at 10-20 mA only.
"""

import asyncio
import os
import time

import pytest
from vxl_drivers.leds.dc4100 import DC4100LED, DC4100Hub
from vxl_drivers.leds.dc4100.box import (
    CHANNELS,
    DC4100,
    DC4100Error,
    Error,
    OperationMode,
    list_units,
    resolve_port,
)

from vxl.cli.devices.session import stop

PORT = os.environ.get("DC4100_PORT")
CH_A, CH_B = (int(c) for c in os.environ.get("DC4100_CHANNELS", "2,3").split(","))
LOW_MA = 10

pytestmark = [pytest.mark.hardware, pytest.mark.skipif(not PORT, reason="set DC4100_PORT to run")]


@pytest.fixture(scope="module")
def hub():
    port = resolve_port(str(PORT))
    with DC4100(port) as unit:
        saved = unit.snapshot()
    h = DC4100Hub(port, device_id="hub")
    try:
        yield h
    finally:
        h.dispose()
        with DC4100(port) as unit:
            assert not any(unit.output(ch) for ch in CHANNELS), "closing the hub must switch every output off"
            unit.restore(saved)
            assert unit.snapshot() == saved


def _channel(hub, device_id, channel, wavelength):
    """An LED device at LOW_MA; the channel's limits and setpoint are put back afterwards."""
    box = hub.box
    saved = (box.max_limit_ma(channel), box.limit_ma(channel), box.current_ma(channel))
    d = DC4100LED(device_id, hub, channel, wavelength=wavelength)
    d.set_power(LOW_MA)
    yield d
    d.dispose()
    box.set_max_limit_ma(channel, saved[0])
    box.set_limit_ma(channel, saved[1])
    box.set_current_ma(channel, saved[2])


@pytest.fixture
def led(hub):
    yield from _channel(hub, "led_a", CH_A, 470)


@pytest.fixture
def led_b(hub):
    yield from _channel(hub, "led_b", CH_B, 530)


def test_identity(hub):
    assert hub.model.startswith("DC41")
    assert hub.manufacturer == "Thorlabs GmbH"
    assert hub.serial_number
    assert hub.firmware_version
    assert hub.port in [port for port, _, _ in list_units()]


def test_every_property_readable(hub):
    for name in ("operation_mode", "selection_mode", "display_brightness_percent", "status_register", "faults"):
        getattr(hub, name)
    for ch in CHANNELS:
        d = DC4100LED(f"ch{ch}", hub, ch, wavelength=500)
        try:
            for name in (
                "wavelength",
                "power",
                "power_range",
                "is_on",
                "control_mode",
                "pins",
                "current_percent",
                "current_limit_ma",
                "max_current_limit_ma",
                "brightness_percent",
                "forward_bias_v",
                "head_name",
                "head_serial_number",
                "head_type",
                "led_connected",
                "faults",
            ):
                getattr(d, name)
        finally:
            d.dispose()


def test_on_off(hub, led):
    led.on()
    assert led.is_on
    assert hub.box.output(CH_A)
    assert led.faults == []
    led.off()
    assert not led.is_on
    assert not hub.box.output(CH_A)


def test_setpoint_changes_while_on(hub, led):
    led.on()
    led.set_power(15)
    assert hub.box.current_ma(CH_A) == 15
    led.set_power(12.6)  # whole mA
    assert hub.box.current_ma(CH_A) == 13
    led.off()


def test_selection_modes(hub, led, led_b):
    hub.selection_mode = "single"
    led.on()
    led_b.on()
    assert not led.is_on  # switching B on switched A off
    assert led_b.is_on
    assert not hub.box.output(CH_A)
    hub.selection_mode = "multi"  # any selection-mode write switches every output off
    assert not led_b.is_on
    assert not hub.box.output(CH_B)
    led.on()
    led_b.on()
    assert led.is_on
    assert led_b.is_on
    hub.all_off()
    assert not led.is_on
    assert not led_b.is_on


def test_current_percent_of_limit(hub, led):
    led.current_limit_ma = 200
    led.current_percent = 5
    assert hub.box.current_ma(CH_A) == 10
    assert led.current_percent == pytest.approx(5.0)


def test_lowering_limit_clips_setpoint(hub, led):
    led.current_limit_ma = 100
    led.set_power(15)
    led.current_limit_ma = 12
    assert hub.box.current_ma(CH_A) == 12
    assert led.power == 12
    led.max_current_limit_ma = 11  # the maximum caps the user limit too
    assert (hub.box.max_limit_ma(CH_A), hub.box.limit_ma(CH_A)) == (11, 11)
    assert led.current_limit_ma == 11
    assert hub.box.current_ma(CH_A) == 11


def test_refusals_are_reported(hub, led):  # noqa: ARG001 - led sets up a known limit and setpoint
    box = hub.box
    box.set_limit_ma(CH_A, 20)
    with pytest.raises(DC4100Error) as e:
        box.set_current_ma(CH_A, 25)
    assert e.value.code == Error.CLIPPED_TO_LIMIT
    box.set_max_limit_ma(CH_A, 30)
    with pytest.raises(DC4100Error) as e:
        box.set_limit_ma(CH_A, 40)
    assert e.value.code == Error.CLIPPED_TO_LIMIT
    assert box.limit_ma(CH_A) == 30
    with pytest.raises(DC4100Error) as e:
        box.set_max_limit_ma(CH_A, 1001)
    assert e.value.code == Error.OUT_OF_RANGE
    with pytest.raises(DC4100Error) as e:
        box.command(f"CC {CH_A - 1} 2.5")
    assert e.value.code == Error.INVALID_PARAMETER
    with pytest.raises(DC4100Error) as e:
        box.set_brightness_percent(CH_A, 50)  # constant-current mode
    assert e.value.code == Error.WRONG_MODE
    with pytest.raises(DC4100Error) as e:
        box.command("BOGUS")
    assert e.value.code == Error.UNKNOWN_COMMAND
    assert box.query("N?") == hub.model  # still in step


def test_analog_mode(hub, led, led_b):
    hub.all_off()
    led.set_control_mode("analog")
    assert hub.box.mode() == OperationMode.EXTERNAL
    assert hub.operation_mode == "external"
    led.on()  # output still gates the channel in external mode
    assert hub.box.output(CH_A)
    led.set_control_mode("software")  # this channel is switched off for the change and on again
    assert hub.box.mode() == OperationMode.CONSTANT_CURRENT
    assert hub.box.output(CH_A)
    hub.selection_mode = "multi"  # switches every output off
    led.on()
    led_b.on()
    with pytest.raises(RuntimeError, match="are on"):  # another channel is on
        led.set_control_mode("analog")
    assert hub.box.mode() == OperationMode.CONSTANT_CURRENT
    hub.all_off()


def test_poller_picks_up_outside_changes(hub, led):
    hub.box.set_output(CH_A, True)  # behind the hub's back, as the front panel would
    deadline = time.monotonic() + 3
    while not led.is_on and time.monotonic() < deadline:
        time.sleep(0.1)
    assert led.is_on
    hub.box.set_output(CH_A, False)


def test_cli_stop_switches_off(hub):
    led = DC4100LED("led_stop", hub, CH_A, wavelength=470)
    led.set_power(LOW_MA)
    led.on()
    controller = led.make_controller()  # closing the controller disposes the LED
    try:
        assert asyncio.run(stop(controller))
        assert not hub.box.output(CH_A)
    finally:
        asyncio.run(controller.close())


def test_command_timing(hub):
    t = time.perf_counter()
    for _ in range(20):
        hub.box.current_ma(CH_A)
    query_s = (time.perf_counter() - t) / 20
    t = time.perf_counter()
    for _ in range(10):
        hub.box.set_display_brightness(hub.box.display_brightness())
    set_s = (time.perf_counter() - t) / 10 / 2  # each loop is one query plus one confirmed set
    assert query_s < 0.04, query_s
    assert set_s < 0.06, set_s
