"""Hardware-free tests for the TOPTICA iBeam smart driver (lasers/ibeam_smart.py) against the fake in ibeam_fake.py."""

import pytest
from rigup.config import DeviceConfig
from rigup.node import LocalNode
from vxl_drivers.lasers.ibeam_smart import IBeamError, IBeamSmartLaser, IBeamSmartLink, Reply
from vxlib.vector import Span

from vxl.cli.devices.session import stop
from vxl.devices.base import Pin
from vxl.devices.light import Laser, LaserHandle


@pytest.fixture
def laser(ibeam):  # noqa: ARG001 - installs the fake port
    device = IBeamSmartLaser("ibeam_405", "COM14")
    yield device
    device.dispose()


# ---- protocol ----------------------------------------------------------------------------
def test_reply_parsing():
    r = Reply("sh pow", "\r\n%SYS-I-077, scaled\r\nPIC  = 002303 uW  \r\n")
    assert r.lines == ["PIC  = 002303 uW"]
    assert r.info == ["%SYS-I-077, scaled"]
    assert Reply("sta la", "sta la\r\n\r\nON\r\n").single() == "ON"  # an echoed command is dropped
    with pytest.raises(IBeamError) as e:
        Reply("bogus", "\r\n%SYS-W-027, command unknown\r\n")
    assert e.value.code == "W-027"
    assert "command unknown" in str(e.value)
    with pytest.raises(IBeamError, match="channel limit") as e:
        Reply("ch 7 pow 1", "\r\n%SYS-E-103, channel limit\r\n")
    assert e.value.code == "E-103"
    fields = Reply("sh sat", "\r\nPmax:   400 mW\r\nfine a: 00FFh = 00255d -> 100.0 %\r\n").fields()
    assert fields == {"Pmax": "400 mW", "fine a": "100.0 %"}
    with pytest.raises(IBeamError, match="one line"):
        Reply("x", "\r\na\r\nb\r\n").single()


def test_link_turns_prompt_on_and_echo_off(ibeam):
    ibeam.prompt = False
    ibeam.echo = True
    link = IBeamSmartLink("COM14")
    assert ibeam.prompt
    assert not ibeam.echo
    assert link.exchange("ver").single() == "iBPs-001A01-05"
    link.close()


def test_link_states_measurements_levels(ibeam):  # noqa: ARG001
    link = IBeamSmartLink("COM14")
    assert link.state("sta la")
    assert link.measurement("sh pow", "mW") == pytest.approx(2.0)  # reported in uW
    assert link.measurement("sh cur", "mA") == 33.0
    assert link.levels() == {1: 0.0, 2: 2.0}
    with pytest.raises(IBeamError, match="expected ON or OFF"):
        link.state("ver")
    with pytest.raises(IBeamError, match="expected mA"):
        link.measurement("sh temp", "mA")
    with pytest.raises(IBeamError, match="no value"):
        link.measurement("ver", "mA")
    link.close()


def test_no_prompt_is_an_error(ibeam):
    link = IBeamSmartLink("COM14")
    ibeam.prompt = False
    with pytest.raises(IBeamError, match="no prompt"):
        link.exchange("ver")
    link.close()


# ---- construction ------------------------------------------------------------------------
def test_open_switches_laser_off_and_reads_identity(laser, ibeam):
    assert issubclass(IBeamSmartLaser, Laser)
    assert laser.kind == "laser"
    assert not ibeam.laser_on  # it was on when the driver opened it
    assert not ibeam.ext
    assert laser.serial_number == "iBEAM-SMART-CD-405HP4X-18328"
    assert laser.firmware_version == "iBPs-001A01-05"
    assert laser.wavelength == 405.0  # from the serial number
    assert laser.max_power_mw == 400.0
    assert laser.power_range == Span(0.0, 400.0)
    assert laser.power == 2.0  # the existing setpoint is kept


def test_configured_wavelength_and_power_cap(ibeam):
    ibeam.levels[2] = 150.0
    device = IBeamSmartLaser("x", "COM14", wavelength=404, max_power_mw=100)
    assert device.wavelength == 404
    assert device.max_power_mw == 100
    assert device.power_range == Span(0.0, 100.0)
    assert ibeam.levels[2] == 100.0  # a setpoint above the cap is lowered on open
    device.dispose()


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"wavelength": 488}, "405 nm laser"),
        ({"power_channel": 3}, "power_channel must be 1 to 2"),
    ],
)
def test_bad_configuration_closes_port_with_laser_off(ibeam, kwargs, match):
    with pytest.raises(ValueError, match=match):
        IBeamSmartLaser("x", "COM14", **kwargs)
    assert not ibeam.laser_on
    assert ibeam.port is not None
    assert not ibeam.port.is_open


def test_unknown_wavelength_needs_configuration(ibeam):
    ibeam.serial_number = "iBEAM-SMART-XYZ"
    with pytest.raises(ValueError, match="configure `wavelength`"):
        IBeamSmartLaser("x", "COM14")
    device = IBeamSmartLaser("x", "COM14", wavelength=640)
    assert device.wavelength == 640
    device.dispose()


@pytest.mark.parametrize(
    "kwargs",
    [{"wavelength": -1}, {"max_power_mw": 0}, {"startup_delay_s": -1}, {"setpoint_tolerance_mw": 0}],
)
def test_bad_arguments_open_nothing(ibeam, kwargs):
    with pytest.raises(ValueError):  # noqa: PT011 - each argument has its own message
        IBeamSmartLaser("x", "COM14", **kwargs)
    assert ibeam.port is None


# ---- laser contract ----------------------------------------------------------------------
def test_on_off(laser, ibeam):
    assert not laser.is_on
    laser.on()
    assert ibeam.laser_on
    assert laser.is_on
    laser.on()  # idempotent
    assert ibeam.log.count("la on") == 1
    laser.off()
    assert not ibeam.laser_on
    laser.off()


def test_on_waits_for_startup(ibeam):  # noqa: ARG001 - installs the fake port
    device = IBeamSmartLaser("x", "COM14", startup_delay_s=0.05)
    device.on()
    assert device.is_on
    device.dispose()


def test_on_refused_raises_and_switches_off(laser, ibeam):
    ibeam.refuse_laser_on = True
    with pytest.raises(IBeamError, match="sta la does not read ON"):
        laser.on()
    assert ibeam.log[-2:] == ["la off", "sta la"]


def test_power(laser, ibeam):
    laser.set_power(12.5)
    assert ibeam.levels[2] == 12.5
    assert "ch 2 pow 12.500" in ibeam.log
    assert laser.power == 12.5
    with pytest.raises(ValueError, match="cannot do 500"):
        laser.set_power(500)
    assert ibeam.levels[2] == 12.5
    with pytest.raises(ValueError, match=r"0\.\.400"):
        laser._set_power(float("nan"))


def test_power_readback_mismatch_raises(laser, ibeam, monkeypatch):
    original = ibeam.handle

    def ignore_power(line):
        return [] if line.startswith("ch 2 pow") else original(line)

    monkeypatch.setattr(ibeam, "handle", ignore_power)
    with pytest.raises(IBeamError, match=r"reads 2\.0 mW after setting 30"):
        laser.set_power(30)


def test_power_channel_option(ibeam):
    device = IBeamSmartLaser("x", "COM14", power_channel=1)
    device.set_power(3)
    assert ibeam.levels == {1: 3.0, 2: 2.0}
    assert device.power == 3.0
    device.dispose()


def test_measurements(laser):
    laser.on()
    assert laser.measured_power_mw == pytest.approx(2.0)
    assert laser.diode_current_ma == 33.0
    assert laser.temperature_c == 25.0
    assert laser.current_limits_ma == {"WARN": 263.0, "SOFT": 263.0, "CLIP": 265.0, "POTI": 275.0}
    assert laser.uptime_s == {"power": 6104, "laser": 4838}


def test_control_mode(laser, ibeam):
    assert laser.pins == [Pin(name="ttl_in", direction="in", kind="digital")]
    assert laser.control_mode == "software"
    laser.set_control_mode("digital")
    assert ibeam.ext
    assert laser.control_mode == "digital"
    laser.set_control_mode("software")
    assert not ibeam.ext
    for mode in ("analog", "mixed"):
        with pytest.raises(ValueError, match="no analog pin"):
            laser.set_control_mode(mode)
    assert not ibeam.ext


def test_control_mode_change_while_on_turns_off_and_on_again(laser, ibeam):
    laser.on()
    laser.set_control_mode("digital")
    assert ibeam.ext
    assert ibeam.laser_on
    assert ibeam.log.count("la off") == 2  # once on open, once for the change
    assert ibeam.log.count("la on") == 2
    laser.set_control_mode("digital")  # the current mode is a no-op
    assert ibeam.log.count("la off") == 2


def test_channels(laser, ibeam):
    laser.channel_1_power_mw = 0.5
    assert ibeam.levels[1] == 0.5
    assert laser.channel_1_power_mw == 0.5
    laser.channel_2_power_mw = 7
    assert laser.power == 7
    laser.channel_2_power_mw = 500  # clamped to the maximum by the property
    assert ibeam.levels[2] == 400.0
    laser.channel_1_enabled = False
    assert not ibeam.enabled[1]
    assert not laser.channel_1_enabled
    laser.channel_2_enabled = False
    assert not laser.channel_2_enabled
    laser.channel_2_enabled = True
    assert ibeam.enabled[2]


def test_fine(laser, ibeam):
    assert laser.fine_enabled
    laser.fine_enabled = False
    assert not ibeam.fine
    assert laser.fine_a_percent == 100.0
    assert laser.fine_b_percent == pytest.approx(9.8)
    laser.fine_b_percent = 20
    assert ibeam.fine_b == 51  # 1/255 steps
    assert laser.fine_b_percent == pytest.approx(20.0)
    with pytest.raises(ValueError, match="0 to 100"):
        laser._set_fine("a", 120)


def test_faults_and_clip_reset(laser, ibeam):
    assert laser.faults == []
    ibeam.clip = "FAIL"
    ibeam.supply = "BAD"
    assert laser.faults == ["clip: FAIL", "supply: BAD"]
    laser.reset_clip()
    assert laser.faults == ["supply: BAD"]


def test_dispose(ibeam):
    device = IBeamSmartLaser("x", "COM14")
    device.on()
    device.dispose()
    assert not ibeam.laser_on
    assert ibeam.port is not None
    assert not ibeam.port.is_open
    device.dispose()
    assert not device.is_on
    with pytest.raises(RuntimeError, match="closed"):
        device.on()


async def test_cli_stop(ibeam):
    device = IBeamSmartLaser("x", "COM14")
    device.on()
    controller = device.make_controller()
    try:
        assert await stop(controller)  # off is the failsafe
        assert not ibeam.laser_on
    finally:
        await controller.close()
    assert not ibeam.port.is_open


async def test_as_laser_on_a_rig_node(ibeam):
    """The Laser API through a handle: units, range, wavelength, power, control mode, on and off."""
    node = LocalNode(node_id="test")
    configs = {
        "laser_405": DeviceConfig(
            target="vxl_drivers.lasers.ibeam_smart.IBeamSmartLaser", init={"port": "COM14", "max_power_mw": 50}
        )
    }
    handles, errors = await node.build_devices(configs)
    assert errors == {}
    laser = LaserHandle.wrap(handles["laser_405"])
    try:
        properties = (await laser.interface()).props
        assert [properties[name].units for name in ("power", "power_range")] == ["mW", "mW"]
        assert await laser.get_wavelength() == 405
        assert await laser.power_range.get() == Span(0, 50)
        await laser.set_power(10)
        await laser.set_control_mode("digital")
        await laser.on()
        assert ibeam.laser_on
        assert ibeam.ext
        assert ibeam.levels[2] == 10.0
        assert await laser.control_mode.get() == "digital"
        await laser.off()
        assert not ibeam.laser_on
    finally:
        await node.close()
    assert not ibeam.port.is_open
