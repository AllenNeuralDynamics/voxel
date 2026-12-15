import asyncio

import pytest
from rigup.config import DeviceConfig
from rigup.device import start_devices
from vxl_drivers.lasers.oxxius.hub import Cmd, OxxiusError, OxxiusHub, Query
from vxl_drivers.lasers.oxxius.lbx import OxxiusLBXLaser
from vxl_drivers.lasers.oxxius.lcx import OxxiusLCXLaser, OxxiusLCXModulator
from vxlib.calibration import PolynomialCalibration

from .conftest import Replies

CALIBRATION = {"kind": "polynomial", "coefficients": [-10.534, 0.915, 0.0081], "domain": [10.6, 100]}


def lbx(hub: OxxiusHub) -> OxxiusLBXLaser:
    return OxxiusLBXLaser("l405", hub, "L6", 405, current_calibration=CALIBRATION)


def test_an_lcx_is_found_by_serial_and_its_refusal_is_not_a_model(combiner: Replies) -> None:
    """An LCX answers INF? with Bad Command, which an earlier driver listed as the laser's model."""
    hub = OxxiusHub("oxx", "COM9")

    assert hub.installed_lasers == {"L3": "LCX 539251", "L6": "LBX-405-180"}
    with pytest.raises(ValueError, match="holds an LCX"):
        hub.reserve("L3", "l405", family="LBX")
    with pytest.raises(ValueError, match="L2 has no laser"):
        hub.reserve("L2", "l405", family="LBX")
    assert combiner.commands.count("L3 ?HID") == 1


@pytest.mark.usefixtures("combiner")
def test_a_slot_belongs_to_1_laser() -> None:
    hub = OxxiusHub("oxx", "COM9")
    hub.reserve("L6", "a", family="LBX")

    with pytest.raises(ValueError, match="already belongs to a"):
        hub.reserve("L6", "b", family="LBX")
    hub.release("L6", "a")
    assert hub.reserve("L6", "b", family="LBX") == "L6"


def test_lbx_opens_off_in_software_control(combiner: Replies) -> None:
    combiner.replies |= {"L6 ?L": "1", "L6 ?ACC": "1", "L6 ?TTL": "1"}

    laser = lbx(OxxiusHub("oxx", "COM9"))

    assert not laser.is_on
    assert laser.control_mode == "software"
    assert laser.power == 50.0


@pytest.mark.usefixtures("combiner")
def test_lbx_digital_power_is_a_calibrated_current_in_percent() -> None:
    """The laser takes and reports its current in percent of nominal, not in mA."""
    laser = lbx(OxxiusHub("oxx", "COM9"))

    laser.set_control_mode("digital")
    laser.set_power(20.0)

    expected = PolynomialCalibration(coefficients=(-10.534, 0.915, 0.0081), domain=(10.6, 100)).inverse(20.0)
    assert laser.current_setpoint_percent == round(expected, 1)
    assert laser.power == 20.0


def test_lbx_is_off_while_its_regulation_changes(combiner: Replies) -> None:
    laser = lbx(OxxiusHub("oxx", "COM9"))
    laser.on()
    start = len(combiner.commands)

    laser.set_control_mode("digital")

    changed = combiner.commands[start:]
    assert changed.index("L6 L 0") < changed.index("L6 ACC 1") < changed.index("L6 L 1")
    assert laser.is_on


def test_lbx_turns_off_when_a_setting_is_refused(combiner: Replies) -> None:
    laser = lbx(OxxiusHub("oxx", "COM9"))
    laser.on()
    combiner.replies["L6 P 30"] = "????"

    with pytest.raises(OxxiusError, match="refused"):
        laser.set_power(30.0)

    assert not laser.is_on
    assert laser.power == 50.0


def test_a_lost_reply_stops_every_later_exchange(combiner: Replies) -> None:
    """Without the refusal, the next command would read the late reply as its own."""
    laser = lbx(OxxiusHub("oxx", "COM9"))
    combiner.replies["L6 ?BT"] = None

    with pytest.raises(OxxiusError, match="no whole reply"):
        _ = laser.temperature_c
    with pytest.raises(OxxiusError, match="out of step"):
        _ = laser.is_on


def test_lcx_power_answered_with_timeout_is_applied(combiner: Replies) -> None:
    """An LCX answers a power command with timeout10 even when it applies it, so only the readback decides."""
    laser = OxxiusLCXLaser("l561", OxxiusHub("oxx", "COM9"), "L3", 561, max_power_mw=220)
    combiner.replies["L3 P 210"] = "timeout10"

    laser.set_power(210.0)

    assert laser.power == 210.0


@pytest.mark.parametrize(
    ("setting", "echo", "readback"),
    [("L6 CM 30", "CM=30.00", Query.CURRENT_SETPOINT), ("L6 ACC 1", "ACC=1", Query.CURRENT_CONTROL)],
    ids=["number", "flag"],
)
def test_a_setting_the_laser_answers_late_still_reads_back(
    combiner: Replies, setting: str, echo: str, readback: Query
) -> None:
    """An LBX whose emission was off for a second is busy for 110 ms after `L 1`: `L5 CM 0` got timeout10, and the
    readback sent at once got the laser's late `CM=0.00` in place of its own reply, which stopped vxl-calibrate-lbx."""
    hub = OxxiusHub("oxx", "COM9")
    hub.set_emission("L6", True)
    combiner.late[setting] = echo

    if readback == Query.CURRENT_SETPOINT:
        hub.set_number("L6", Cmd.CURRENT, readback, 30)
    else:
        hub.set_flag("L6", Cmd.CURRENT_CONTROL, readback, True)

    assert hub.query("L6", readback) == setting.rsplit(" ", 1)[1]


def test_a_query_the_laser_answers_late_is_asked_again(combiner: Replies) -> None:
    """The laser's power, read just after `on()` from an LBX still busy turning on, got timeout10 and was refused."""
    laser = lbx(OxxiusHub("oxx", "COM9"))
    laser.on()
    combiner.replies["L6 ?P"] = "0.5"
    combiner.late["L6 ?P"] = "0.5"

    assert laser.measured_power_mw == 0.5
    assert combiner.commands[-2:] == ["L6 ?P", "L6 ?P"]


@pytest.mark.parametrize("setpoint", ["5.0", "98.3", "190.0"])
def test_an_lbx_is_left_alone_while_it_turns_on(combiner: Replies, setpoint: str) -> None:
    """An LBX turning on is busy for 0.6 ms per mW of its setpoint. At 98.3 mW, `?SC` sent at once answered `.00` for
    `0.00`, and its next readback `?`, which stopped vxl-calibrate-lbx."""
    combiner.replies |= {"L6 ?SP": setpoint, "L6 ?SC": "26.00"}
    hub = OxxiusHub("oxx", "COM9")

    hub.set_emission("L6", True)

    assert hub.number("L6", Query.CURRENT_SETPOINT) == 26


def test_modulator_uses_the_combiners_inputs_for_its_slot(combiner: Replies) -> None:
    """The combiner refuses `L3 TTL`; the modulator's inputs are `TTL3` and `AM3`."""
    for refused in ("L3 TTL 0", "L3 TTL 1", "L3 AM 0", "L3 AM 1"):
        combiner.replies[refused] = "Bad Command"
    modulator = OxxiusLCXModulator("aom561", OxxiusHub("oxx", "COM9"), "L3", max_output_power_mw=200)
    replies = combiner.replies

    modulator.set_control_mode("digital")
    modulator.set_power(25.0)
    modulator.on()
    assert (replies["?TTL3"], replies["?AM3"], replies["?PL3"]) == ("TTL3=1", "AM3=0", "50.0")

    modulator.set_control_mode("analog")
    assert (replies["?TTL3"], replies["?AM3"], replies["?PL3"]) == ("TTL3=0", "AM3=1", "200.0")

    modulator.off()
    assert (replies["?TTL3"], replies["?AM3"], replies["?PL3"]) == ("TTL3=0", "AM3=0", "0.0")


def test_hub_close_stops_a_laser_whose_own_close_did_not_run(combiner: Replies) -> None:
    hub = OxxiusHub("oxx", "COM9")
    lbx(hub).on()

    hub.dispose()
    hub.dispose()

    assert combiner.replies["L6 ?L"] == "0"
    combiner.port.close.assert_called_once()


async def test_lasers_reach_the_hub_from_their_own_threads(combiner: Replies) -> None:
    """A laser that held the hub's lock while calling the hub, which runs on the hub's thread, hung the shell."""
    combiner.replies["L6 ?BT"] = "25.0"
    oxxius = "vxl_drivers.lasers.oxxius"
    controllers, errors = await start_devices(
        {
            "oxx": DeviceConfig(target=f"{oxxius}.hub.OxxiusHub", init={"port": "COM9"}),
            "l405": DeviceConfig(
                target=f"{oxxius}.lbx.OxxiusLBXLaser",
                init={"hub": "oxx", "prefix": "L6", "wavelength": 405, "current_calibration": CALIBRATION},
            ),
            "l561": DeviceConfig(
                target=f"{oxxius}.lcx.OxxiusLCXLaser",
                init={"hub": "oxx", "prefix": "L3", "wavelength": 561, "max_power_mw": 220},
            ),
        }
    )
    assert not errors
    try:
        async with asyncio.timeout(10):
            first, second = controllers["l405"], controllers["l561"]
            for step in await asyncio.gather(
                first.execute("set_control_mode", "digital"),
                second.execute("set_power", 200.0),
                first.execute("set_power", 20.0),
                first.execute("on"),
                second.execute("on"),
            ):
                assert step, step
            readings = await first.get_props("is_on", "control_mode", "current_setpoint_percent", "temperature_c")
            assert all(readings.results.values()), readings
    finally:
        for name in ("l405", "l561", "oxx"):
            await controllers[name].close()

    # Every exchange ran on the hub's thread, from the lasers' setup on.
    assert {thread for _, thread in combiner.writes} == {"device-oxx"}
    assert (combiner.replies["L6 ?L"], combiner.replies["L3 ?L"]) == ("0", "0")
