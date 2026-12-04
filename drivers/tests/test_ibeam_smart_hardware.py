"""Tests against a real TOPTICA iBeam smart. Two tiers:

* ``IBEAM_PORT=COM14``: read-only. Only queries are sent (plus ``echo off`` / ``prom on``); the driver itself is not
  constructed, since opening it switches the laser off. Emission is never changed.
* ``IBEAM_ALLOW_EMISSION=1`` as well: the laser is switched off and on and its settings changed, with the power
  capped at ``IBEAM_MAX_TEST_MW`` (default 5 mW). Only run with the beam path safe (blocked or terminated). The
  laser's state (diode, channel enables and powers, external input, FINE) is saved first and restored at the end,
  so a laser found emitting emits again.

    IBEAM_PORT=COM14 pytest -m hardware drivers/tests/test_ibeam_smart_hardware.py -v
"""

import os

import pytest
from vxl_drivers.lasers.ibeam_smart import Check, IBeamError, IBeamSmartLaser, IBeamSmartLink

PORT = os.environ.get("IBEAM_PORT")
EMISSION = os.environ.get("IBEAM_ALLOW_EMISSION") == "1"
CAP_MW = float(os.environ.get("IBEAM_MAX_TEST_MW", "5"))

pytestmark = [pytest.mark.hardware, pytest.mark.skipif(not PORT, reason="set IBEAM_PORT to run")]
emission = pytest.mark.skipif(not EMISSION, reason="set IBEAM_ALLOW_EMISSION=1 (beam path safe) to switch the laser")


@pytest.fixture
def link():
    lk = IBeamSmartLink(str(PORT))
    yield lk
    lk.close()


# ---- read-only ---------------------------------------------------------------------------
def test_identity(link):
    assert link.exchange("id").lines[-1].startswith("SN: iBEAM-SMART")
    assert link.exchange("ver").single()
    sat = link.exchange("sh sat").fields()
    assert float(sat["Pmax"].split()[0]) > 0
    assert int(sat["channels"]) >= 1


def test_readings(link):
    assert set(link.levels()) >= {1, 2}
    assert link.measurement("sh pow", "mW") >= 0
    assert link.measurement("sh cur", "mA") >= 0
    assert 10 < link.measurement("sh temp", "C") < 45
    for query in ("sta la", "sta ch 1", "sta ch 2", "sta ext", "sta fine"):
        link.state(query)
    assert {check: link.exchange(check).single() for check in Check} == {
        Check.CLIP: "PASS",
        Check.TEMPERATURE: "PASS",
        Check.SUPPLY: "GOOD",
    }
    assert len(link.exchange("sh limit").lines) == 4
    assert len(link.exchange("sh timer").lines) == 2


def test_refusals_keep_the_link_in_step(link):
    with pytest.raises(IBeamError) as e:
        link.exchange("bogus")
    assert e.value.code == "W-027"
    with pytest.raises(IBeamError) as e:
        link.exchange("sta bogus")
    assert link.exchange("ver").single()


# ---- emission ----------------------------------------------------------------------------
@pytest.fixture(scope="module")
def laser():
    link = IBeamSmartLink(str(PORT))
    saved = {
        "la": link.state("sta la"),
        "ch": {ch: link.state(f"sta ch {ch}") for ch in (1, 2)},
        "levels": link.levels(),
        "ext": link.state("sta ext"),
        "fine": link.state("sta fine"),
        "fine_ab": {k: link.exchange("sh sat").fields()[f"fine {k}"].split()[0] for k in ("a", "b")},
    }
    link.close()
    device = IBeamSmartLaser("ibeam", str(PORT), max_power_mw=CAP_MW)
    try:
        yield device
    finally:
        device.dispose()
        lk = IBeamSmartLink(str(PORT))
        try:
            for ch, p in saved["levels"].items():
                lk.exchange(f"ch {ch} pow {p:.3f}")
            for k, v in saved["fine_ab"].items():
                lk.exchange(f"fine {k} {v}")
            lk.exchange("fine on" if saved["fine"] else "fine off")
            lk.exchange("en ext" if saved["ext"] else "di ext")
            for ch, on in saved["ch"].items():
                lk.exchange(f"en {ch}" if on else f"di {ch}")
            if saved["la"]:
                lk.exchange("la on")
            assert lk.levels() == saved["levels"]
            assert lk.state("sta la") == saved["la"]
        finally:
            lk.close()


@emission
def test_open_switches_off(laser):
    assert not laser.is_on
    assert laser.max_power_mw == CAP_MW
    assert laser.wavelength > 0


@emission
def test_on_power_off(laser):
    laser.set_power(1.0)
    laser.on()
    assert laser.is_on
    assert laser.power == 1.0
    assert laser.diode_current_ma > 0
    laser.set_power(1.5)  # changed while on
    assert laser._link.levels()[2] == 1.5
    laser.off()
    assert not laser.is_on


@emission
def test_power_capped(laser):
    with pytest.raises(ValueError, match="cannot do"):
        laser.set_power(CAP_MW * 10)
    laser.channel_2_power_mw = CAP_MW * 10  # clamped by the property
    assert laser._link.levels()[2] == CAP_MW


@emission
def test_digital_control_toggle(laser):
    laser.set_control_mode("digital")
    assert laser.control_mode == "digital"
    laser.set_control_mode("software")
    assert laser.control_mode == "software"


@emission
def test_channel_and_fine_settings(laser):
    for name in ("channel_1_enabled", "channel_2_enabled", "fine_enabled"):
        value = getattr(laser, name)
        setattr(laser, name, not value)
        assert getattr(laser, name) == (not value)
        setattr(laser, name, value)
    b = laser.fine_b_percent
    laser.fine_b_percent = 20
    assert laser.fine_b_percent == pytest.approx(20, abs=0.5)
    laser.fine_b_percent = b
