"""Hardware tests for an Oxxius L4cc/L6cc combiner.

Set ``OXXIUS_PORT`` for discovery and readings: these send queries only. Set ``OXXIUS_LBX_SLOT`` (an LBX whose
emission is off, such as ``L6``) to also open a laser on it and change its control mode and setpoints. Emission
stays off; cleanup restores the slot's settings.

The remaining tests require ``OXXIUS_ALLOW_EMISSION=1`` and a blocked or terminated beam path. They switch the LBX on
at ``OXXIUS_MAX_TEST_MW`` or less (default 5 mW). With ``OXXIUS_LCX_SLOT`` (such as ``L3``) they also switch the
LCX and its modulator, which stops a running LCX: it starts again only after its own warm-up.
"""

import asyncio
import os
from collections.abc import Generator
from contextlib import closing
from dataclasses import dataclass
from math import isfinite
from time import monotonic, sleep

import pytest
from rigup.config import DeviceConfig
from rigup.device import start_devices
from vxl_drivers.lasers.oxxius.hub import Cmd, Input, OxxiusError, OxxiusHub, Query
from vxl_drivers.lasers.oxxius.lbx import OxxiusLBXLaser
from vxl_drivers.lasers.oxxius.lcx import OxxiusLCXLaser, OxxiusLCXModulator

PORT = os.environ.get("OXXIUS_PORT")
LBX_SLOT = os.environ.get("OXXIUS_LBX_SLOT")
LCX_SLOT = os.environ.get("OXXIUS_LCX_SLOT")
EMISSION = os.environ.get("OXXIUS_ALLOW_EMISSION") == "1"
# A wide, safe calibration: it only has to be increasing. Power from it is a request, never a measurement.
CALIBRATION = {"kind": "polynomial", "coefficients": [0.0, 1.0], "domain": [1.0, 100.0]}

pytestmark = [pytest.mark.hardware, pytest.mark.skipif(not PORT, reason="set OXXIUS_PORT to run")]
lbx_slot = pytest.mark.skipif(not LBX_SLOT, reason="set OXXIUS_LBX_SLOT to an LBX whose emission is off")
emission = pytest.mark.skipif(not EMISSION, reason="set OXXIUS_ALLOW_EMISSION=1 (beam path safe) to switch lasers")


@pytest.fixture
def hub() -> Generator[OxxiusHub]:
    assert PORT
    with closing(_Closing(OxxiusHub("oxx", PORT))) as closer:
        yield closer.hub


def test_discovery(hub: OxxiusHub) -> None:
    installed = hub.installed_lasers
    assert installed
    assert all(label.startswith(("LBX-", "LCX ")) for label in installed.values())
    assert all(not label.endswith(("????", "Bad Command", "Not authorized")) for label in installed.values())


def test_readings(hub: OxxiusHub) -> None:
    for prefix, label in hub.installed_lasers.items():
        assert 10 < hub.number(prefix, Query.TEMPERATURE) < 45
        assert hub.number(prefix, Query.POWER) >= 0
        assert hub.number(prefix, Query.MAX_POWER) > 0
        hub.emission(prefix)
        if label.startswith("LBX"):
            assert hub.number(prefix, Query.CURRENT_SETPOINT) >= 0
            hub.flags(prefix, Query.CURRENT_CONTROL, Query.DIGITAL, Query.ANALOG)
        else:
            assert hub.linked_power(prefix) >= 0
            hub.input(prefix, Input.DIGITAL)
            hub.input(prefix, Input.ANALOG)


def test_refusals_keep_replies_in_step(hub: OxxiusHub) -> None:
    prefix = next(iter(hub.installed_lasers))
    with pytest.raises(OxxiusError, match="refused"):
        hub._ask(f"{prefix} ?ZZZ")
    assert hub.number(prefix, Query.TEMPERATURE) > 0


@dataclass(frozen=True)
class LbxSettings:
    regulation: bool
    digital: bool
    analog: bool
    emission: bool
    power_mw: float
    current_percent: float

    @classmethod
    def read(cls, hub: OxxiusHub, prefix: str) -> "LbxSettings":
        regulation, digital, analog = hub.flags(prefix, Query.CURRENT_CONTROL, Query.DIGITAL, Query.ANALOG)
        return cls(
            regulation,
            digital,
            analog,
            hub.emission(prefix),
            hub.number(prefix, Query.POWER_SETPOINT),
            hub.number(prefix, Query.CURRENT_SETPOINT),
        )

    def restore(self, hub: OxxiusHub, prefix: str) -> None:
        hub.set_emission(prefix, False)
        hub.set_flag(prefix, Cmd.DIGITAL, Query.DIGITAL, False)
        hub.set_flag(prefix, Cmd.ANALOG, Query.ANALOG, False)
        hub.set_flag(prefix, Cmd.CURRENT_CONTROL, Query.CURRENT_CONTROL, self.regulation)
        hub.set_number(prefix, Cmd.POWER, Query.POWER_SETPOINT, self.power_mw)
        hub.set_number(prefix, Cmd.CURRENT, Query.CURRENT_SETPOINT, self.current_percent)
        hub.set_flag(prefix, Cmd.DIGITAL, Query.DIGITAL, self.digital)
        hub.set_flag(prefix, Cmd.ANALOG, Query.ANALOG, self.analog)
        if self.emission:
            hub.set_emission(prefix, True)


def _open() -> OxxiusHub:
    assert PORT
    return OxxiusHub("oxx", PORT)


@pytest.fixture
def lbx() -> Generator[str]:
    """The LBX slot, its settings saved before the test and restored after it. A slot that may emit is refused."""
    assert LBX_SLOT
    with closing(_Closing(_open())) as closer:
        hub = closer.hub
        if not hub.installed_lasers.get(LBX_SLOT, "").startswith("LBX"):
            pytest.fail(f"{LBX_SLOT} holds no LBX: {hub.installed_lasers}")
        saved = LbxSettings.read(hub, LBX_SLOT)
    if saved.emission and not EMISSION:
        pytest.fail(f"{LBX_SLOT} may emit: pick a slot whose emission is off, or set OXXIUS_ALLOW_EMISSION=1")
    try:
        yield LBX_SLOT
    finally:
        with closing(_Closing(_open())) as closer:
            saved.restore(closer.hub, LBX_SLOT)
            assert LbxSettings.read(closer.hub, LBX_SLOT) == saved


@lbx_slot
def test_lbx_opens_off_in_software_control(lbx: str) -> None:
    prefix = lbx
    hub = _open()
    laser = OxxiusLBXLaser("lbx", hub, prefix, 405, current_calibration=CALIBRATION)
    try:
        assert not laser.is_on
        assert laser.control_mode == "software"
        assert hub.flags(prefix, Query.CURRENT_CONTROL, Query.DIGITAL, Query.ANALOG) == [False, False, False]
        assert laser.power_range.low == pytest.approx(1.0)
    finally:
        laser.dispose()
    assert hub.reserved_lasers == []
    hub.dispose()


@lbx_slot
def test_lbx_modes_and_setpoints_while_off(lbx: str) -> None:
    prefix = lbx
    hub = _open()
    laser = OxxiusLBXLaser("lbx", hub, prefix, 405, current_calibration=CALIBRATION)
    try:
        laser.set_power(3.0)
        assert hub.number(prefix, Query.POWER_SETPOINT) == pytest.approx(3.0, abs=0.05)

        laser.set_control_mode("digital")
        assert laser.control_mode == "digital"
        assert laser.current_setpoint_percent == pytest.approx(3.0, abs=0.05)
        laser.set_power(4.2)
        assert laser.current_setpoint_percent == pytest.approx(4.2, abs=0.05)

        laser.set_control_mode("analog")
        assert laser.control_mode == "analog"
        assert hub.number(prefix, Query.POWER_SETPOINT) == pytest.approx(4.2, abs=0.05)

        laser.set_control_mode("software")
        assert laser.control_mode == "software"
        assert not laser.is_on
    finally:
        laser.dispose()
        hub.dispose()


@lbx_slot
async def test_lbx_through_controllers(lbx: str) -> None:
    """The laser and the hub each built and run on their own thread, as in the shell and the station."""
    assert PORT
    oxxius = "vxl_drivers.lasers.oxxius"
    controllers, errors = await start_devices(
        {
            "oxx": DeviceConfig(target=f"{oxxius}.hub.OxxiusHub", init={"port": PORT}),
            "lbx": DeviceConfig(
                target=f"{oxxius}.lbx.OxxiusLBXLaser",
                init={"hub": "oxx", "prefix": lbx, "wavelength": 405, "current_calibration": CALIBRATION},
            ),
        }
    )
    assert not errors, errors
    controller = controllers["lbx"]
    try:
        async with asyncio.timeout(20):
            assert await controller.execute("set_control_mode", "digital")
            assert await controller.execute("set_power", 5.0)
            readings = await controller.get_props("is_on", "control_mode", "current_setpoint_percent", "temperature_c")
            assert all(readings.results.values()), readings
            assert await controller.execute("set_control_mode", "software")
    finally:
        await controller.close()
        await controllers["oxx"].close()


@emission
@lbx_slot
def test_lbx_answers_in_step_while_it_starts(lbx: str) -> None:
    """Off for a second, an LBX is busy after `L 1` for about 0.6 ms per mW of its power setpoint, so at its full
    setpoint the combiner answers its first command `timeout10`, then gives the late reply to the next command. At
    0 % current the laser stays below its threshold."""
    prefix = lbx
    hub = _open()
    try:
        hub.set_emission(prefix, False)
        hub.set_flag(prefix, Cmd.DIGITAL, Query.DIGITAL, False)
        hub.set_flag(prefix, Cmd.ANALOG, Query.ANALOG, False)
        hub.set_flag(prefix, Cmd.CURRENT_CONTROL, Query.CURRENT_CONTROL, True)
        hub.set_number(prefix, Cmd.CURRENT, Query.CURRENT_SETPOINT, 0)
        hub.set_number(prefix, Cmd.POWER, Query.POWER_SETPOINT, hub.number(prefix, Query.MAX_POWER))
        for first in ("query", "setting"):
            sleep(1.5)
            hub.set_emission(prefix, True)
            if first == "query":
                assert hub.number(prefix, Query.POWER) < 1
            else:
                hub.set_number(prefix, Cmd.CURRENT, Query.CURRENT_SETPOINT, 0)
            assert hub.flag(prefix, Query.CURRENT_CONTROL)
            hub.set_emission(prefix, False)
    finally:
        hub.set_emission(prefix, False)
        hub.dispose()


@pytest.fixture(scope="module")
def cap_mw() -> float:
    cap = float(os.environ.get("OXXIUS_MAX_TEST_MW", "5"))
    if not isfinite(cap) or cap <= 0:
        pytest.fail("OXXIUS_MAX_TEST_MW must be finite and positive")
    return cap


@emission
@lbx_slot
def test_lbx_on_and_off(lbx: str, cap_mw: float) -> None:
    prefix = lbx
    hub = _open()
    laser = OxxiusLBXLaser("lbx", hub, prefix, 405, current_calibration=CALIBRATION)
    try:
        target = min(cap_mw, laser.power_range.high)
        laser.set_power(target)
        laser.on()
        assert laser.is_on
        # The laser's own reading settles within about a second; on an LBX-405-180 it read 4.2 mW at a 5 mW setpoint.
        deadline = monotonic() + 3
        while (reading := laser.measured_power_mw) < target / 2 and monotonic() < deadline:
            sleep(0.2)
        assert target / 2 <= reading <= target * 1.5
        laser.off()
        assert not laser.is_on
    finally:
        laser.dispose()
        hub.dispose()


@emission
@pytest.mark.skipif(not LCX_SLOT, reason="set OXXIUS_LCX_SLOT to switch an LCX and its modulator")
def test_lcx_and_modulator(hub: OxxiusHub) -> None:
    assert LCX_SLOT
    was_on = hub.emission(LCX_SLOT)
    saved = (hub.input(LCX_SLOT, Input.DIGITAL), hub.input(LCX_SLOT, Input.ANALOG), hub.linked_power(LCX_SLOT))
    power = hub.number(LCX_SLOT, Query.POWER_SETPOINT)
    # The laser first: opening it stops the LCX, so the modulator's inputs change while no light reaches it.
    laser = OxxiusLCXLaser("lcx", hub, LCX_SLOT, 561, max_power_mw=power)
    modulator = OxxiusLCXModulator("aom", hub, LCX_SLOT, max_output_power_mw=200)
    try:
        assert not laser.is_on
        assert hub.linked_power(LCX_SLOT) == 0
        modulator.set_control_mode("digital")
        modulator.set_power(10.0)
        modulator.on()
        assert hub.input(LCX_SLOT, Input.DIGITAL)
        assert hub.linked_power(LCX_SLOT) == pytest.approx(20.0, abs=0.05)
        modulator.off()
        assert hub.linked_power(LCX_SLOT) == 0

        # Analog control links the full scale and lets the wire set the level.
        modulator.set_control_mode("analog")
        modulator.on()
        assert hub.input(LCX_SLOT, Input.ANALOG)
        assert not hub.input(LCX_SLOT, Input.DIGITAL)
        assert hub.linked_power(LCX_SLOT) == pytest.approx(200.0, abs=0.05)
        modulator.off()
        assert not hub.input(LCX_SLOT, Input.ANALOG)
        assert hub.linked_power(LCX_SLOT) == 0

        laser.set_power(power - 10)
        assert laser.power == pytest.approx(power - 10, abs=0.05)
        laser.set_power(power)
        laser.on()
        assert laser.is_on
        laser.off()
        assert not laser.is_on
    finally:
        modulator.dispose()
        laser.dispose()
        hub.set_number(LCX_SLOT, Cmd.POWER, Query.POWER_SETPOINT, power, settle_s=3.0)
        hub.set_linked_power(LCX_SLOT, saved[2])
        hub.set_input(LCX_SLOT, Input.DIGITAL, saved[0])
        hub.set_input(LCX_SLOT, Input.ANALOG, saved[1])
        if was_on:
            hub.set_emission(LCX_SLOT, True)


class _Closing:
    def __init__(self, hub: OxxiusHub) -> None:
        self.hub = hub

    def close(self) -> None:
        self.hub.dispose()
