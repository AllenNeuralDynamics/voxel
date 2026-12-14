import asyncio
from threading import Event
from unittest.mock import Mock

import pytest
from rigup.config import DeviceConfig
from rigup.node import LocalNode
from vxl_core.devices.light import LaserHandle
from vxl_drivers.lasers.ibeam import IBeamSmartLaser
from vxl_drivers.lasers.ibeam.link import IBeamError


class SerialReplies:
    """Representative query replies for rigup's first read. Tests script only the writes they exercise."""

    def __init__(self) -> None:
        self.port = Mock(baudrate=115_200, in_waiting=0, is_open=True)
        self.port.read.return_value = b""
        self.port.read_until.side_effect = self._reply
        self.responses = {
            "echo off": "",
            "id": "READ:INF\r\nSN: iBEAM-SMART-CD-405HP4X-18328",
            "ver": "iBPs-001A01-05",
            "sh sat": (
                "channels: 2\r\nPmax: 400 mW\r\nfine a: 00FFh = 00255d -> 100.0 %\r\nfine b: 0019h = 00025d -> 9.8 %"
            ),
            "la off": "",
            "di ext": "",
            "sta la": "OFF",
            "sta ext": "OFF",
            "sh level pow": "CH1, PWR: 0.000 mW\r\nCH2, PWR: 2.000 mW",
            "sta ch 1": "ON",
            "sta ch 2": "ON",
            "sta fine": "ON",
            "sh pow": "PIC  = 000000 uW",
            "sh cur": "LDC  = 000.0 mA",
            "sh temp": "TEMP = 025.0 C",
            "sh limit": "WARN:263.0 mA\r\nSOFT:263.0 mA\r\nCLIP:265.0 mA\r\nPOTI:275.0 mA",
            "sh timer": "PowerUP: 00006104 s\r\nLaserUP: 00004838 s",
            "sta clip": "PASS",
            "sta temp": "PASS",
            "sta supp": "GOOD",
        }

    def _reply(self, prompt: bytes, **_options: object) -> bytes:
        command = self.port.write.call_args.args[0].decode("ascii").strip()
        return self.responses[command].encode("ascii") + b"\r\n" + prompt

    @property
    def commands(self) -> list[str]:
        return [write.args[0].decode("ascii").strip() for write in self.port.write.call_args_list]


@pytest.fixture
def serial(monkeypatch: pytest.MonkeyPatch) -> SerialReplies:
    script = SerialReplies()
    monkeypatch.setattr("vxl_drivers.serial.serial.Serial", Mock(return_value=script.port))
    return script


def test_open_caps_both_channel_setpoints(serial: SerialReplies) -> None:
    serial.responses.update(
        {"sh level pow": "CH1, PWR: 20 mW\r\nCH2, PWR: 50 mW", "ch 1 pow 5.000": "", "ch 2 pow 5.000": ""}
    )

    def confirm_level(data: bytes) -> None:
        if data == b"ch 1 pow 5.000\r\n":
            serial.responses["sh level pow"] = serial.responses["sh level pow"].replace("20 mW", "5 mW")
        elif data == b"ch 2 pow 5.000\r\n":
            serial.responses["sh level pow"] = serial.responses["sh level pow"].replace("50 mW", "5 mW")

    serial.port.write.side_effect = confirm_level
    laser = IBeamSmartLaser("laser", "fake", max_power_mw=5)
    try:
        assert laser.channel_1_power_mw == laser.channel_2_power_mw == 5
        assert laser.wavelength == 405
        assert laser.power_range.high == 5
    finally:
        laser.dispose()


@pytest.mark.parametrize("pmax", ["nan mW", "400 mA"])
def test_unusable_power_limit_closes_the_port(serial: SerialReplies, pmax: str) -> None:
    serial.responses["sh sat"] = f"channels: 2\r\nPmax: {pmax}"
    with pytest.raises(IBeamError):
        IBeamSmartLaser("laser", "fake")
    assert "la off" in serial.commands
    serial.port.close.assert_called_once()


def test_micro_watt_hardware_limit_bounds_the_milliwatt_setting(serial: SerialReplies) -> None:
    serial.responses["sh sat"] = "channels: 2\r\nPmax: 400 uW"
    serial.responses["sh level pow"] = "CH1, PWR: 0 mW\r\nCH2, PWR: 0 mW"
    laser = IBeamSmartLaser("laser", "fake")
    try:
        assert laser.power_range.high == pytest.approx(0.4)
        with pytest.raises(ValueError, match="cannot do"):
            laser.set_power(1.0)
    finally:
        laser.dispose()


def test_wrong_device_identity_releases_port_without_switching_diode(serial: SerialReplies) -> None:
    serial.responses["id"] = "SN: other-controller"
    with pytest.raises(IBeamError):
        IBeamSmartLaser("laser", "fake", wavelength=405)
    assert "la off" not in serial.commands
    assert "la on" not in serial.commands
    serial.port.close.assert_called_once()


def test_incompatible_channel_layout_fails_during_open(serial: SerialReplies) -> None:
    serial.responses["sh sat"] = "channels: 1\r\nPmax: 400 mW"
    with pytest.raises((IBeamError, ValueError), match="channel"):
        IBeamSmartLaser("laser", "fake", power_channel=1)
    serial.port.close.assert_called_once()


def test_quoted_false_does_not_opt_in_to_digital_modulation(monkeypatch: pytest.MonkeyPatch) -> None:
    port = Mock(side_effect=AssertionError("port opened with invalid settings"))
    monkeypatch.setattr("vxl_drivers.serial.serial.Serial", port)
    config = DeviceConfig(
        target="vxl_drivers.lasers.ibeam.IBeamSmartLaser", init={"port": "fake", "digital_modulation": "false"}
    )

    with pytest.raises(ValueError, match="digital_modulation"):
        IBeamSmartLaser("laser", **config.init)
    port.assert_not_called()


def test_software_only_head_rejects_digital_control(serial: SerialReplies) -> None:
    serial.responses["sta ext"] = "%SYS-W-027, command unknown"
    laser = IBeamSmartLaser("laser", "fake")
    try:
        assert laser.pins == []
        with pytest.raises(ValueError, match="digital"):
            laser.set_control_mode("digital")
        assert "en ext" not in serial.commands
    finally:
        laser.dispose()


def test_digital_gating_requires_the_bias_channel_to_stay_off(serial: SerialReplies) -> None:
    laser = IBeamSmartLaser("laser", "fake", digital_modulation=True)
    try:
        assert laser.channel_1_enabled
        with pytest.raises((IBeamError, ValueError), match=r"bias|channel 1"):
            laser.set_control_mode("digital")
        assert laser.control_mode == "software"
        assert "en ext" not in serial.commands

        serial.responses.update({"sta ch 1": "OFF", "en ext": ""})

        def confirm_gate(data: bytes) -> None:
            if data == b"en ext\r\n":
                serial.responses["sta ext"] = "ON"

        serial.port.write.side_effect = confirm_gate
        laser.set_control_mode("digital")
        assert laser.control_mode == "digital"
        with pytest.raises(ValueError, match="bias"):
            laser.channel_1_enabled = True
        assert "en 1" not in serial.commands
    finally:
        laser.dispose()


def test_software_enable_does_not_arm_the_diode_if_its_power_channel_stays_off(serial: SerialReplies) -> None:
    laser = IBeamSmartLaser("laser", "fake", power_channel=1)
    serial.responses.update({"sta ch 1": "OFF", "en 1": ""})
    try:
        with pytest.raises(IBeamError):
            laser.on()
        assert "en 1" in serial.commands
        assert "la on" not in serial.commands
        assert not laser.is_on
    finally:
        laser.dispose()


def test_refused_control_mode_change_leaves_emission_off(serial: SerialReplies) -> None:
    laser = IBeamSmartLaser("laser", "fake", digital_modulation=True)
    serial.responses.update({"sta ch 1": "OFF", "sta la": "ON", "en ext": "%SYS-E-103, refused"})

    def confirm_off(data: bytes) -> None:
        if data == b"la off\r\n":
            serial.responses["sta la"] = "OFF"

    serial.port.write.side_effect = confirm_off
    try:
        with pytest.raises(IBeamError, match="refused"):
            laser.set_control_mode("digital")
        assert not laser.is_on
        assert "la on" not in serial.commands
    finally:
        laser.dispose()


def test_unconfirmed_enable_attempts_switch_off(serial: SerialReplies) -> None:
    laser = IBeamSmartLaser("laser", "fake")
    serial.responses["la on"] = ""
    serial.port.write.reset_mock()
    try:
        with pytest.raises(IBeamError, match="ON"):
            laser.on()
        assert serial.commands[-2:] == ["la off", "sta la"]
    finally:
        laser.dispose()


def test_dispose_releases_port_even_if_switch_off_is_refused(serial: SerialReplies) -> None:
    laser = IBeamSmartLaser("laser", "fake")
    serial.responses["la off"] = "%SYS-E-103, refused"
    with pytest.raises(IBeamError, match="refused"):
        laser.dispose()
    serial.port.write.reset_mock()
    laser.dispose()
    serial.port.write.assert_not_called()
    serial.port.close.assert_called_once()


def test_power_write_rejects_a_stale_readback_on_the_configured_channel(serial: SerialReplies) -> None:
    laser = IBeamSmartLaser("laser", "fake", power_channel=1)
    serial.responses["ch 1 pow 2.000"] = ""
    try:
        # Channel 2 already reads 2 mW, but channel 1 still reads zero.
        with pytest.raises(IBeamError, match="channel 1"):
            laser.set_power(2.0)
    finally:
        laser.dispose()


async def test_managed_off_waits_only_for_the_pending_enable_readback(serial: SerialReplies) -> None:
    node = LocalNode()
    try:
        handles, errors = await node.build_devices(
            {"laser": DeviceConfig(target="vxl_drivers.lasers.ibeam.IBeamSmartLaser", init={"port": "fake"})}
        )
        assert not errors
        laser = LaserHandle.wrap(handles["laser"])
        loop = asyncio.get_running_loop()
        checking_enable = asyncio.Event()
        release_readback = Event()
        serial.responses["la on"] = ""

        def pending_enable(data: bytes) -> None:
            if data == b"la on\r\n":
                serial.responses["sta la"] = "ON"
            elif data == b"sta la\r\n" and serial.responses["sta la"] == "ON":
                loop.call_soon_threadsafe(checking_enable.set)
                if not release_readback.wait(2.0):
                    raise TimeoutError("enable readback was never released")
            elif data == b"la off\r\n":
                serial.responses["sta la"] = "OFF"

        serial.port.write.side_effect = pending_enable
        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            group.create_task(laser.on())
            try:
                await checking_enable.wait()
                group.create_task(laser.off())
                await asyncio.sleep(0)
            finally:
                release_readback.set()
        assert not await laser.is_on.get()
        switches = [command for command in serial.commands if command in {"la on", "la off"}]
        assert switches[-2:] == ["la on", "la off"]
    finally:
        await node.close()
    serial.port.close.assert_called_once()
