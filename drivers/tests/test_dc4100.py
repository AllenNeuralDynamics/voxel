"""Hardware-free tests for the DC4100 hub and LED channel devices against the fake unit in dc4100_fake.py."""

import asyncio
import logging

import pytest
import yaml
from rigup.config import RigConfig
from rigup.interface import ChoiceValue
from rigup.rig import Rig
from vxl_drivers.leds.dc4100 import DC4100LED, DC4100Hub
from vxl_drivers.leds.dc4100.box import DC4100, DC4100Error, Error
from vxl_drivers.leds.dc4100.hub import ChannelReservedError

from vxl.cli.devices.session import stop
from vxl.devices.base import Pin
from vxl.devices.light import Laser

SLOW = 3600.0  # poll intervals that keep the background pollers out of the way after their first pass


@pytest.fixture
def hub(dc4100_bus, monkeypatch):  # noqa: ARG001 - installs the fake port
    monkeypatch.setattr(DC4100Hub, "SLOW_POLL_S", SLOW)
    h = DC4100Hub("COM13", device_id="hub", poll_interval_s=SLOW)
    yield h
    h.dispose()


@pytest.fixture
def led(hub):
    d = DC4100LED("led_470", hub, 2, wavelength=470)
    yield d
    d.dispose()


# ---- hub ---------------------------------------------------------------------------------
def test_hub_identity(hub):
    assert hub.model == "DC4104"
    assert hub.serial_number == "M00959046"
    assert hub.manufacturer == "Thorlabs GmbH"
    assert hub.firmware_version == "1.4.0"
    assert hub.port == "COM13"
    assert hub.operation_mode == "constant current"


@pytest.mark.parametrize("spec", ["M00959046", "TL8CB9I1"])
def test_hub_opens_by_serial_number(dc4100_bus, spec):  # noqa: ARG001
    h = DC4100Hub(spec, poll_interval_s=SLOW)
    assert h.port == "COM13"
    h.dispose()


def test_hub_accepts_an_open_box(dc4100_bus):  # noqa: ARG001
    h = DC4100Hub(DC4100("COM13"), poll_interval_s=SLOW)
    assert h.model == "DC4104"
    h.dispose()


def test_brightness_mode_normalised_on_open(dc4100_bus, dc4100):  # noqa: ARG001
    dc4100.m = 1
    h = DC4100Hub("COM13", poll_interval_s=SLOW)
    assert dc4100.m == 0
    h.dispose()


def test_selection_mode_applied_only_when_given(dc4100_bus, dc4100):  # noqa: ARG001
    h = DC4100Hub("COM13", poll_interval_s=SLOW)
    assert h.selection_mode == "single"  # left as found
    assert isinstance(h.selection_mode, ChoiceValue)
    assert h.selection_mode.options == ("multi", "single")
    h.dispose()
    h = DC4100Hub("COM13", selection_mode="multi", poll_interval_s=SLOW)
    assert dc4100.sm == 0
    h.selection_mode = "single"
    assert dc4100.sm == 1
    h.dispose()


def test_bad_hub_arguments_open_nothing(dc4100_bus):
    with pytest.raises(ValueError, match="selection_mode"):
        DC4100Hub("COM13", selection_mode="both")
    with pytest.raises(ValueError, match="poll_interval_s"):
        DC4100Hub("COM13", poll_interval_s=0)
    assert dc4100_bus.opened == []


def test_hub_open_failure_closes_port(dc4100_bus, dc4100):
    dc4100.model = "PM100"
    with pytest.raises(DC4100Error):
        DC4100Hub("COM13")
    assert not dc4100_bus.ports["COM13"].is_open


def test_display_brightness(hub, dc4100):
    hub.display_brightness_percent = 30
    assert dc4100.b == 30
    assert hub.display_brightness_percent == 30
    hub.display_brightness_percent = 150  # clamped by the property's range
    assert dc4100.b == 100


def test_reservations(hub):
    hub.reserve(1, "a")
    with pytest.raises(ChannelReservedError, match="reserved by 'a'"):
        hub.reserve(1, "b")
    with pytest.raises(ValueError, match="1 to 4"):
        hub.reserve(5, "b")
    assert hub.available_channels() == [2, 3, 4]
    assert hub.reserved_channels == {1: "a"}
    with pytest.raises(ValueError, match="not reserved by 'b'"):
        hub.release(1, "b")
    hub.release(1, "a")
    assert hub.available_channels() == [1, 2, 3, 4]


def test_hub_close_switches_everything_off(dc4100_bus, dc4100):  # noqa: ARG001
    h = DC4100Hub("COM13", selection_mode="multi", poll_interval_s=SLOW)
    for c in dc4100.channels:
        c.o = 1
    h.dispose()
    assert not any(c.o for c in dc4100.channels)
    assert h.confirmed_off()
    h.dispose()  # idempotent
    with pytest.raises(RuntimeError, match="closed"):
        h.reserve(1, "x")


def test_hub_faults(hub, dc4100):
    dc4100.status_extra = 0x8 | (0x2000 << 2)
    hub._update_fast_state()
    assert hub.faults == ["over temperature", "LED open (channel 2)"]
    assert hub.status_register == 0x8 | 0x8000


def test_all_off(hub, dc4100):
    hub.selection_mode = "multi"
    dc4100.ch(0).o = dc4100.ch(3).o = 1
    hub.all_off()
    assert not any(c.o for c in dc4100.channels)


# ---- LED channel -------------------------------------------------------------------------
def test_led_is_a_laser_in_ma(led):
    assert issubclass(DC4100LED, Laser)
    assert led.kind == "laser"
    assert led.unit == "mA"
    assert led.pins == [Pin(name="analog_in", direction="in", kind="analog")]
    assert led.channel == 2
    assert led.wavelength == 470
    assert led.head_type == "NO_EEPROM"
    assert led.head_name == "n/a"
    assert led.head_serial_number == "n/a"
    assert led.forward_bias_v == 0.0
    assert led.brightness_percent == 1.0
    assert led.led_connected
    assert led.faults == []


def test_led_switches_channel_off_on_open(hub, dc4100):
    dc4100.ch(2).o = 1
    d = DC4100LED("x", hub, 3, wavelength=530)
    assert dc4100.ch(2).o == 0
    d.dispose()


def test_wavelength_from_head(hub, dc4100):
    dc4100.ch(0).wl = 455.0
    d = DC4100LED("x", hub, 1)
    assert d.wavelength == 455.0
    d.dispose()
    d = DC4100LED("x", hub, 1, wavelength=457)  # agrees within 5 nm
    assert d.wavelength == 457
    d.dispose()


@pytest.mark.parametrize(
    ("stored", "configured", "match"), [(0.0, None, "stores no wavelength"), (455.0, 530, "reports 455.0 nm")]
)
def test_wavelength_errors_release_channel(hub, dc4100, stored, configured, match):
    dc4100.ch(0).wl = stored
    with pytest.raises(ValueError, match=match):
        DC4100LED("x", hub, 1, wavelength=configured)
    assert 1 in hub.available_channels()


def test_bad_led_arguments(hub):
    with pytest.raises(ValueError, match="integer"):
        DC4100LED("x", hub, True)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValueError, match="positive"):
        DC4100LED("x", hub, 1, wavelength=-1)
    with pytest.raises(ValueError, match="1 to 4"):
        DC4100LED("x", hub, 0, wavelength=470)


def test_same_channel_twice_refused(hub, led):  # noqa: ARG001
    with pytest.raises(ChannelReservedError):
        DC4100LED("other", hub, 2, wavelength=470)


def test_on_off(led, dc4100):
    assert not led.is_on
    led.on()
    assert dc4100.ch(1).o == 1
    assert led.is_on
    led.on()  # idempotent; nothing to wait for
    led.off()
    assert dc4100.ch(1).o == 0
    assert not led.is_on
    led.off()


def test_single_selection_switches_other_channel_off(hub, led, dc4100):
    other = DC4100LED("led_530", hub, 4, wavelength=530)
    led.on()
    other.on()
    assert [c.o for c in dc4100.channels] == [0, 0, 0, 1]
    assert not led.is_on  # the hub re-read every channel
    assert other.is_on
    hub.selection_mode = "multi"  # switches every output off; the cache follows
    assert not other.is_on
    led.on()
    other.on()
    assert led.is_on
    assert other.is_on
    other.dispose()


def test_enable_that_does_not_take_raises_and_switches_off(led, dc4100):
    dc4100.refuse_output = True
    dc4100.status_extra = 0x2000 << 2  # LED open on channel 2
    led._hub._update_fast_state()
    with pytest.raises(DC4100Error, match=r"did not switch on.*LED open"):
        led.on()
    assert dc4100.log[-6:-4] == ["O 1 0", "E?"]  # the cleanup switch-off, then each channel's state is re-read
    assert not led.is_on


def test_power_is_the_current_setpoint(led, dc4100):
    led.set_power(25)
    assert dc4100.ch(1).cc == 25
    assert led.power == 25.0
    led.set_power(12.6)  # whole mA: rounded
    assert dc4100.ch(1).cc == 13
    led.set_power(0)
    assert dc4100.ch(1).cc == 0


def test_power_range_follows_limit(led, dc4100):
    assert (led.power_range.low, led.power_range.high) == (0.0, 1000.0)
    led.current_limit_ma = 200
    assert led.power_range.high == 200.0
    with pytest.raises(ValueError, match="cannot do 500"):
        led.set_power(500)
    with pytest.raises(ValueError, match="cannot do nan"):
        led.set_power(float("nan"))
    assert dc4100.ch(1).cc == 10
    with pytest.raises(ValueError, match="finite"):
        led._set_power(float("nan"))


def test_power_readback_mismatch_raises(led, dc4100, monkeypatch):
    monkeypatch.setattr(dc4100, "_set_cc", lambda *_: None)  # the unit ignores the write
    with pytest.raises(DC4100Error, match="reads 10 mA after setting 30"):
        led.set_power(30)


def test_current_percent(led, dc4100):
    led.current_percent = 50
    assert dc4100.ch(1).cc == 500
    led.current_limit_ma = 300  # lowers the setpoint to the limit
    assert dc4100.ch(1).cc == 300
    assert led.current_percent == 100.0
    led.current_percent = 10
    assert dc4100.ch(1).cc == 30
    assert led.current_percent == pytest.approx(10.0)


def test_current_percent_with_zero_limit(led):
    led.current_limit_ma = 0
    assert led.current_percent == 0.0


def test_limits(led, dc4100):
    led.current_limit_ma = 250
    assert dc4100.ch(1).l == 250
    assert led.current_limit_ma == 250
    led.max_current_limit_ma = 100  # caps the user limit and the setpoint
    assert (dc4100.ch(1).ml, dc4100.ch(1).l) == (100, 100)
    assert led.max_current_limit_ma == 100
    assert led.current_limit_ma == 100
    assert led.current_limit_ma.maximum == 100.0
    led.current_limit_ma = 500  # clamped to the maximum limit by the property
    assert dc4100.ch(1).l == 100


def test_control_modes(hub, led, dc4100):
    assert led.control_mode == "software"
    led.set_control_mode("analog")
    assert dc4100.m == 2
    assert led.control_mode == "analog"
    assert hub.operation_mode == "external"
    led.set_control_mode("analog")  # unchanged: nothing sent
    led.set_control_mode("software")
    assert dc4100.m == 0
    with pytest.raises(ValueError, match="no digital pin"):
        led.set_control_mode("digital")
    with pytest.raises(ValueError, match="no digital pin"):
        led.set_control_mode("mixed")


def test_mode_change_restarts_this_channel(led, dc4100):
    led.on()
    sent = len(dc4100.log)
    led.set_control_mode("analog")
    assert dc4100.m == 2
    assert led.is_on
    assert dc4100.ch(1).o == 1
    assert [c for c in dc4100.log[sent:] if c.startswith(("O ", "M "))] == ["O 1 0", "M 2", "O 1 1"]


def test_mode_change_refused_while_another_channel_is_on(led, dc4100):
    hub = led._hub
    hub.selection_mode = "multi"
    led.on()
    dc4100.ch(0).o = 1  # another channel, switched on from the front panel
    with pytest.raises(RuntimeError, match=r"\[1\] are on"):
        led.set_control_mode("analog")
    assert dc4100.m == 0
    assert dc4100.ch(1).o == 1  # this channel was left as it was


def test_mode_set_outside_driver(hub, led, dc4100):
    dc4100.m = 1
    hub._update_slow_state()
    with pytest.raises(DC4100Error, match="BRIGHTNESS mode"):
        _ = led.control_mode
    led.set_control_mode("software")  # takes the unit back
    assert dc4100.m == 0


def test_front_panel_change_reaches_cache_on_poll(hub, led, dc4100):
    dc4100.ch(1).o = 1
    assert not led.is_on  # cached until the next poll
    hub._update_fast_state()
    assert led.is_on
    dc4100.ch(1).cc = 44
    hub._update_slow_state()
    assert led.power == 44


def test_poll_failure_keeps_other_fields(hub, led, dc4100, monkeypatch, caplog):
    def broken(_ch):
        raise DC4100Error("O? 1", "garbled")

    dc4100.status_extra = 0x2
    with monkeypatch.context() as m, caplog.at_level(logging.ERROR):
        m.setattr(hub.box, "output", broken)
        hub._update_fast_state()
    assert "Error polling output" in caplog.text
    assert led.faults == ["supply fault"]


def test_led_faults(led, dc4100):
    dc4100.status_extra = 0x2 | (0x200000 << 2) | (0x20 << 4)  # supply, limit on 2, no LED on 3
    led._hub._update_fast_state()
    assert led.faults == ["supply fault", "limit (channel 2)"]
    assert led.led_connected


def test_led_close_switches_off_and_releases(hub, dc4100):
    d = DC4100LED("x", hub, 1, wavelength=470)
    d.on()
    d.dispose()
    assert dc4100.ch(0).o == 0
    assert 1 in hub.available_channels()
    d.dispose()
    assert not d.is_on
    with pytest.raises(RuntimeError, match="closed"):
        d.on()


def test_led_close_after_hub_close(dc4100_bus, dc4100):  # noqa: ARG001
    h = DC4100Hub("COM13", poll_interval_s=SLOW)
    d = DC4100LED("x", h, 1, wavelength=470)
    d.on()
    h.dispose()
    assert dc4100.ch(0).o == 0
    assert not d.is_on
    d.dispose()  # nothing left to switch off


def test_unknown_command_does_not_desync(hub, led):
    with pytest.raises(DC4100Error) as e:
        hub.box.command("XYZ")
    assert e.value.code == Error.UNKNOWN_COMMAND
    led.set_power(21)
    assert led.power == 21


def test_cli_stop_switches_off(hub, dc4100):
    led = DC4100LED("x", hub, 2, wavelength=470)
    led.on()
    controller = led.make_controller()  # closing the controller disposes the LED
    try:
        assert asyncio.run(stop(controller))  # off is the LED's failsafe
        assert dc4100.ch(1).o == 0
    finally:
        asyncio.run(controller.close())
    assert 2 in hub.available_channels()


def test_hub_all_off_is_a_failsafe(dc4100_bus, dc4100):  # noqa: ARG001
    hub = DC4100Hub("COM13", selection_mode="multi", poll_interval_s=SLOW)
    dc4100.ch(0).o = dc4100.ch(2).o = 1
    controller = hub.make_controller()  # closing the controller disposes the hub
    try:
        assert asyncio.run(stop(controller))
        assert not any(c.o for c in dc4100.channels)
    finally:
        asyncio.run(controller.close())
    assert hub._confirmed_off  # the controller closed its loop, so the hub takes no calls now


async def test_built_from_rig_config(dc4100_bus, dc4100, monkeypatch):
    """A rig builds the hub and both LEDs, then gives each its own thread: calls from an LED hop to the hub's."""
    monkeypatch.setattr(DC4100Hub, "SLOW_POLL_S", SLOW)
    config = RigConfig.model_validate(
        yaml.safe_load(
            """
devices:
  led_driver:
    target: vxl_drivers.leds.dc4100.DC4100Hub
    init: {box: M00959046, selection_mode: multi, poll_interval_s: 3600}
  led_470:
    target: vxl_drivers.leds.dc4100.DC4100LED
    init: {hub: led_driver, channel: 1, wavelength: 470}
  led_530:
    target: vxl_drivers.leds.dc4100.DC4100LED
    init: {hub: led_driver, channel: 3, wavelength: 530}
"""
        )
    )
    rig = Rig(config)
    try:
        await rig.open()
        assert rig.build_errors == {}
        assert sorted(rig.devices) == ["led_470", "led_530", "led_driver"]
        assert (await rig.devices["led_470"].interface()).kind == "laser"
        assert (await rig.devices["led_driver"].interface()).kind == "generic"
        for device_id in ("led_470", "led_530"):
            await rig.devices[device_id].call("on")
        assert [c.o for c in dc4100.channels] == [1, 0, 1, 0]
        led = rig.devices["led_470"]
        await led.call("set_power", 40)
        assert dc4100.ch(0).cc == 40
        for device_id, handle in rig.devices.items():  # every declared property reads, through the hub for an LED
            values = await handle.props.get_values()
            assert set(values) == set((await handle.interface()).props), device_id
        assert await led.props.get_value("power") == 40.0
        assert await led.props.get_value("wavelength") == 470.0
        assert await led.props.get_value("control_mode") == "software"
        assert (await led.interface()).props["power"].units == "mA"
    finally:
        await rig.close()
    assert not any(c.o for c in dc4100.channels)
    assert not dc4100_bus.ports["COM13"].is_open
