"""Hardware tests for a two-channel TOPTICA iBeam smart.

Set ``IBEAM_PORT`` for telemetry and protocol checks. These leave emission alone and change only serial echo and
prompt settings. The remaining tests require ``IBEAM_ALLOW_EMISSION=1`` and a blocked or terminated beam path.
Set ``IBEAM_DIGITAL_MODULATION=1`` to include mode readback on a head with the digital pulse board.

``IBEAM_MAX_TEST_MW`` (default 5 mW) caps each channel's setpoint. Cleanup restores the original settings.
If the laser was emitting, cleanup switches it on again only after setup, shutdown and restoration succeed.
"""

import os
from collections.abc import Generator
from contextlib import closing
from math import isfinite

import pytest
from vxl_drivers.lasers.ibeam import IBeamSmartLaser
from vxl_drivers.lasers.ibeam.laser import Check
from vxl_drivers.lasers.ibeam.link import IBeamError, IBeamSmartLink

PORT = os.environ.get("IBEAM_PORT")
EMISSION = os.environ.get("IBEAM_ALLOW_EMISSION") == "1"
PULSE_BOARD = os.environ.get("IBEAM_DIGITAL_MODULATION") == "1"

pytestmark = [pytest.mark.hardware, pytest.mark.skipif(not PORT, reason="set IBEAM_PORT to run")]
emission = pytest.mark.skipif(not EMISSION, reason="set IBEAM_ALLOW_EMISSION=1 (beam path safe) to switch the laser")


@pytest.fixture
def link() -> Generator[IBeamSmartLink]:
    assert PORT
    with closing(IBeamSmartLink(PORT)) as link:
        yield link


def test_identity(link: IBeamSmartLink) -> None:
    assert link.exchange("id").lines[-1].startswith("SN: iBEAM-SMART")
    assert link.exchange("ver").single()
    sat = link.exchange("sh sat").fields()
    assert float(sat["Pmax"].split()[0]) > 0
    assert int(sat["channels"]) >= 2


def test_readings(link: IBeamSmartLink) -> None:
    assert set(link.levels()) >= {1, 2}
    assert link.measurement("sh pow", "mW") >= 0
    assert link.measurement("sh cur", "mA") >= 0
    assert 10 < link.measurement("sh temp", "C") < 45
    for query in ("sta la", "sta ch 1", "sta ch 2", "sta fine"):
        link.state(query)
    assert {check: link.exchange(check).single() for check in Check} == {
        Check.CLIP: "PASS",
        Check.TEMPERATURE: "PASS",
        Check.SUPPLY: "GOOD",
    }
    assert len(link.exchange("sh limit").lines) == 4
    assert len(link.exchange("sh timer").lines) == 2


def test_refusals_keep_the_link_in_step(link: IBeamSmartLink) -> None:
    with pytest.raises(IBeamError) as e:
        link.exchange("bogus")
    assert e.value.code == "W-027"
    with pytest.raises(IBeamError) as e:
        link.exchange("sta bogus")
    assert link.exchange("ver").single()


@pytest.fixture(scope="module")
def cap_mw() -> float:
    cap = float(os.environ.get("IBEAM_MAX_TEST_MW", "5"))
    if not isfinite(cap) or cap <= 0:
        pytest.fail("IBEAM_MAX_TEST_MW must be finite and positive")
    return cap


@pytest.fixture(scope="module")
def laser(cap_mw: float) -> Generator[IBeamSmartLaser]:
    assert PORT
    with closing(IBeamSmartLink(PORT)) as link:
        serial_number = link.serial_number()
        was_on = link.state("sta la")
        levels = link.levels()
        channels = {ch: link.state(f"sta ch {ch}") for ch in levels}
        try:
            external = link.state("sta ext")
        except IBeamError as error:
            if PULSE_BOARD or error.code != "W-027":
                raise
            external = None
        fine = link.state("sta fine")
        sat = link.exchange("sh sat").fields()
        fine_levels = {key: sat[f"fine {key}"].split()[0] for key in ("a", "b")}

    restore_emission = False
    try:
        device = IBeamSmartLaser("ibeam", PORT, max_power_mw=cap_mw, digital_modulation=PULSE_BOARD)
        try:
            if device.serial_number != serial_number:
                pytest.fail("laser changed after its settings were saved")
            yield device
        finally:
            device.dispose()
        restore_emission = was_on
    finally:
        with closing(IBeamSmartLink(PORT)) as link:
            if link.serial_number() != serial_number:
                pytest.fail("refusing to restore settings to a different laser")
            try:
                if link.state("sta la"):
                    link.exchange("la off")
                    assert not link.state("sta la")
                if external is not None and link.state("sta ext"):
                    link.exchange("di ext")
                    assert not link.state("sta ext")
                for ch, power in levels.items():
                    link.exchange(f"ch {ch} pow {power:.3f}")
                for name, value in fine_levels.items():
                    link.exchange(f"fine {name} {value}")
                link.exchange("fine on" if fine else "fine off")
                for ch, enabled in channels.items():
                    link.exchange(f"en {ch}" if enabled else f"di {ch}")
                assert all(link.state(f"sta ch {ch}") == enabled for ch, enabled in channels.items())
                if external:
                    link.exchange("en ext")
                if external is not None:
                    assert link.state("sta ext") == external

                assert link.levels() == levels
                assert link.state("sta fine") == fine
                restored = link.exchange("sh sat").fields()
                assert all(restored[f"fine {key}"].split()[0] == value for key, value in fine_levels.items())
                if restore_emission:
                    link.exchange("la on")
                assert link.state("sta la") == restore_emission
            except BaseException:
                link.exchange("la off")
                assert not link.state("sta la")
                raise


@emission
def test_open_switches_off(laser: IBeamSmartLaser, cap_mw: float) -> None:
    assert not laser.is_on
    assert 0 < laser.max_power_mw <= cap_mw
    assert laser.wavelength > 0


@emission
def test_on_power_off(laser: IBeamSmartLaser) -> None:
    laser.channel_1_enabled = False
    laser.fine_enabled = False
    laser.channel_2_enabled = True
    first = min(1.0, laser.max_power_mw / 2)
    second = min(1.5, laser.max_power_mw)
    laser.set_power(first)
    try:
        laser.on()
        assert laser.is_on
        assert laser.power == pytest.approx(first, abs=0.0005)
        assert laser.diode_current_ma > 0
        laser.set_power(second)
        assert laser.power == pytest.approx(second, abs=0.0005)
    finally:
        laser.off()
    assert not laser.is_on


@emission
def test_power_capped(laser: IBeamSmartLaser) -> None:
    with pytest.raises(ValueError, match="cannot do"):
        laser.set_power(laser.max_power_mw * 10)
    laser.channel_2_power_mw = laser.max_power_mw * 10
    assert laser.channel_2_power_mw == pytest.approx(laser.max_power_mw, abs=0.0005)


@emission
@pytest.mark.skipif(not PULSE_BOARD, reason="set IBEAM_DIGITAL_MODULATION=1 for a head with the digital pulse board")
def test_pulse_board_mode_readback(laser: IBeamSmartLaser) -> None:
    laser.channel_1_enabled = False
    try:
        laser.set_control_mode("digital")
        assert laser.control_mode == "digital"
    finally:
        laser.set_control_mode("software")
    assert laser.control_mode == "software"


@emission
def test_channel_and_fine_settings(laser: IBeamSmartLaser) -> None:
    for name in ("channel_1_enabled", "channel_2_enabled", "fine_enabled"):
        value = getattr(laser, name)
        setattr(laser, name, not value)
        assert getattr(laser, name) == (not value)
        setattr(laser, name, value)
    b = laser.fine_b_percent
    laser.fine_b_percent = 20
    assert laser.fine_b_percent == pytest.approx(20, abs=0.5)
    laser.fine_b_percent = b
