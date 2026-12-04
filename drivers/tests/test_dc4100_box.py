"""Hardware-free tests for the DC4100 serial protocol (leds/dc4100/box.py) against the fake unit in dc4100_fake.py."""

import pytest
from dc4100_fake import FakeDC4100
from vxl_drivers.leds.dc4100 import box
from vxl_drivers.leds.dc4100.box import DC4100, DC4100Error, Error, HeadType, OperationMode, SelectionMode, Status


@pytest.fixture
def unit(dc4100_bus):  # noqa: ARG001 - installs the fake port
    u = DC4100("COM13")
    yield u
    u.close()


def test_identity_on_open(unit, dc4100):
    assert unit.identity == box.Identity("Thorlabs GmbH", "DC4104", "M00959046", "1.4.0")
    assert dc4100.log[:5] == ["", "H?", "N?", "S?", "V?"]  # an empty line ends any partial command first


def test_open_discards_stale_replies(dc4100_bus):
    dc4100_bus.leftover["COM13"] = b"1000\r\n"  # a reply a previous session never read
    with DC4100("COM13") as u:
        assert u.identity.manufacturer == "Thorlabs GmbH"


def test_not_a_dc4100_closes_port(dc4100_bus):
    dc4100_bus.add("COM7", FakeDC4100(model="ITC4001"))
    with pytest.raises(DC4100Error, match="not a DC4100"):
        DC4100("COM7")
    assert not dc4100_bus.ports["COM7"].is_open


def test_no_reply_raises(dc4100_bus, dc4100):
    dc4100.silent = True
    with pytest.raises(DC4100Error, match="no reply"):
        DC4100("COM13")
    assert not dc4100_bus.ports["COM13"].is_open


def test_command_confirmed_with_error_query(unit, dc4100):
    unit.set_current_ma(2, 25)
    assert dc4100.log[-2:] == ["CC 1 25", "E?"]  # channel 2 is index 1 on the wire
    assert unit.current_ma(2) == 25


def test_refused_command_raises_and_keeps_value(unit, dc4100):
    with pytest.raises(DC4100Error) as e:
        unit.set_limit_ma(1, 1200)  # above the maximum limit
    assert e.value.code == Error.OUT_OF_RANGE
    assert "Out of range" in str(e.value)
    assert unit.limit_ma(1) == 1000
    assert dc4100.error == 0  # E? cleared the queue


def test_clipped_setpoint_raises(unit):
    unit.set_limit_ma(3, 50)
    with pytest.raises(DC4100Error) as e:
        unit.set_current_ma(3, 80)
    assert e.value.code == Error.CLIPPED_TO_LIMIT
    assert "LED 3" in e.value.message
    assert unit.current_ma(3) == 50


def test_limit_above_maximum_clipped(unit):
    unit.set_max_limit_ma(2, 50)
    with pytest.raises(DC4100Error) as e:
        unit.set_limit_ma(2, 80)
    assert e.value.code == Error.CLIPPED_TO_LIMIT
    assert unit.limit_ma(2) == 50


def test_selection_mode_write_switches_outputs_off(unit):
    unit.set_output(2, True)
    unit.set_selection_mode(SelectionMode.SINGLE)  # unchanged, still switches off
    assert not unit.output(2)


def test_unknown_command_then_next_query_is_in_step(unit):
    with pytest.raises(DC4100Error) as e:
        unit.command("BOGUS 1")
    assert e.value.code == Error.UNKNOWN_COMMAND
    assert unit.query("S?") == "M00959046"  # the E? reply that followed was drained


def test_query_error_reply_raises(unit):
    with pytest.raises(DC4100Error) as e:
        unit.query("CC? 7")
    assert e.value.code == Error.INVALID_CHANNEL


def test_wrong_mode_for_brightness(unit):
    with pytest.raises(DC4100Error) as e:
        unit.set_brightness_percent(1, 50)
    assert e.value.code == Error.WRONG_MODE
    unit.set_mode(OperationMode.BRIGHTNESS)
    unit.set_brightness_percent(1, 12.5)
    assert unit.brightness_percent(1) == 12.5


def test_brightness_sent_in_exponent_format(unit, dc4100):
    unit.set_mode(OperationMode.BRIGHTNESS)
    unit.set_brightness_percent(4, 1.5)
    assert "BP 3 1.50000000e+00" in dc4100.log


@pytest.mark.parametrize("channel", [0, 5, True, 1.0])
def test_channel_validated_before_sending(unit, dc4100, channel):
    sent = len(dc4100.log)
    with pytest.raises(ValueError, match="1 to 4"):
        unit.output(channel)
    assert len(dc4100.log) == sent


def test_outputs_and_all_channels(unit, dc4100):
    unit.set_selection_mode(SelectionMode.MULTI)
    unit.set_output(1, True)
    unit.set_output(3, True)
    assert [unit.output(ch) for ch in box.CHANNELS] == [True, False, True, False]
    unit.set_output(None, False)
    assert "O -1 0" in dc4100.log
    assert not any(unit.output(ch) for ch in box.CHANNELS)


def test_single_selection_switches_others_off(unit):
    assert unit.selection_mode() == SelectionMode.SINGLE
    unit.set_output(1, True)
    unit.set_output(2, True)
    assert [unit.output(ch) for ch in box.CHANNELS] == [False, True, False, False]


def test_unit_settings(unit):
    unit.set_mode(OperationMode.EXTERNAL)
    assert unit.mode() == OperationMode.EXTERNAL
    unit.set_display_brightness(40)
    assert unit.display_brightness() == 40
    with pytest.raises(DC4100Error):
        unit.set_display_brightness(140)


def test_head_information(unit, dc4100):
    assert unit.head_type(1) == HeadType.NO_EEPROM
    assert unit.head_name(1) == "n/a"
    assert unit.wavelength_nm(1) == 0.0
    dc4100.ch(1).t, dc4100.ch(1).wl, dc4100.ch(1).fb = 2, 470.0, 3.1
    assert unit.head_type(2) == HeadType.ONE_CHANNEL
    assert unit.wavelength_nm(2) == 470.0
    assert unit.forward_bias_v(2) == pytest.approx(3.1)
    dc4100.ch(1).t = 77
    assert unit.head_type(2) == 77  # an unlisted type is passed through


def test_status_register_bits():
    s = Status(0x2 | 0x8 | (0x20 << 2) | (0x2000 << 6) | (0x200000 << 4) | 0x10000000)
    assert s.supply_fault
    assert s.over_temperature
    assert [s.no_led(ch) for ch in box.CHANNELS] == [False, True, False, False]
    assert [s.led_open(ch) for ch in box.CHANNELS] == [False, False, False, True]
    assert [s.limit_reached(ch) for ch in box.CHANNELS] == [False, False, True, False]
    assert s.unit_faults() == ["supply fault", "over temperature"]
    assert s.channel_faults(2) == ["no LED (channel 2)"]
    assert Status(0x10000000).unit_faults() == []  # interface-refresh bit, set after output changes, is not a fault


def test_snapshot_restore_roundtrip(unit):
    before = unit.snapshot()
    unit.set_selection_mode(SelectionMode.MULTI)
    unit.set_display_brightness(10)
    unit.set_max_limit_ma(2, 300)
    unit.set_limit_ma(1, 200)
    unit.set_current_ma(4, 77)
    unit.set_mode(OperationMode.BRIGHTNESS)
    unit.set_brightness_percent(3, 42.0)
    unit.set_output(2, True)
    assert unit.snapshot() != before
    unit.restore(before)
    assert unit.snapshot() == before


def test_resolve_port_by_name_usb_or_label_serial(dc4100_bus):
    assert box.resolve_port("COM99") == "COM99"  # a port name is used as given
    assert box.resolve_port("/dev/ttyUSB0") == "/dev/ttyUSB0"
    assert box.resolve_port("TL8CB9I1") == "COM13"  # Windows adds an A to the FTDI serial
    assert box.resolve_port("tl8cb9i1a") == "COM13"
    assert dc4100_bus.opened == []
    assert box.resolve_port("M00959046") == "COM13"  # only the unit knows its label serial: it is asked
    assert not dc4100_bus.ports["COM13"].is_open


def test_resolve_port_skips_busy_ports(dc4100_bus):
    dc4100_bus.add("COM20", FakeDC4100(serial_number="M00000002"), usb_serial="TLXXXXXXA")
    dc4100_bus.busy.add("COM13")
    assert box.resolve_port("M00000002") == "COM20"
    with pytest.raises(ValueError, match=r"No DC4100 with serial number 'M1'.*COM13.*COM20"):
        box.resolve_port("M1")


def test_list_units(dc4100_bus):  # noqa: ARG001
    assert box.list_units() == [("COM13", "TL8CB9I1A", "DC4104 - 4 Channel LED Driver (COM13)")]
