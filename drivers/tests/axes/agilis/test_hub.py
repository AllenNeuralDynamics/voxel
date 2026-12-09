"""Channel recovery and cleanup against scripted serial replies."""

from unittest.mock import Mock

import pytest
from vxl_drivers.axes.agilis import AgilisBusyError, AgilisCommandError, AgilisCommunicationError, AgilisHub


class ScriptedPort(Mock):
    def reply_with(self, *lines: str) -> None:
        self.read_until.side_effect = [line.encode("ascii") + b"\r\n" if line else b"" for line in lines]

    @property
    def sent(self) -> list[str]:
        return [call.args[0].decode("ascii").strip() for call in self.write.call_args_list]


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch) -> ScriptedPort:
    serial = ScriptedPort(baudrate=921_600, in_waiting=0)
    serial.read.return_value = b""
    monkeypatch.setattr("vxl_drivers.serial.serial.Serial", Mock(return_value=serial))
    monkeypatch.setattr("vxl_drivers.axes.agilis._hub.COMMAND_GAP_S", 0.0)
    return serial


def test_lost_channel_ack_cannot_redirect_a_stop_or_move(port: ScriptedPort) -> None:
    port.reply_with("AG-UC8 v2.2.1", "TE0")
    hub = AgilisHub("test")
    port.reply_with("CC1", "1TS0", "2TS0", "")
    with pytest.raises(AgilisCommunicationError, match="no reply"):
        hub.command(2, 1, "PR", 99)
    assert port.sent[-2:] == ["CC2", "TE"]

    port.write.reset_mock()
    port.reply_with("")
    with pytest.raises(AgilisCommunicationError, match="CC"):
        hub.stop(1, 1)
    port.reply_with("CC2")
    hub.stop(1, 1)
    assert port.sent == ["CC?", "CC?"]

    port.reply_with("TE0", "1TS0", "2TS0", "TE0", "TE0")
    hub.stop(2, 1)
    hub.command(1, 1, "PR", 7)
    assert port.sent[2:] == ["1ST", "TE", "1TS", "2TS", "CC1", "TE", "1PR7", "TE"]


def test_parked_channel_keeps_its_readings_while_another_axis_moves(port: ScriptedPort) -> None:
    port.reply_with("AG-UC8 v2.2.1", "TE0")
    hub = AgilisHub("test")
    hub.reserve_axis(1, 1)
    port.reply_with("CC1", "1TS0", "2TS0", "PH1", "1TP12", "TE0", "TE0")
    hub.command(2, 1, "PR", 7)

    port.reply_with("1TS1", "1TS1", "1TS1")
    assert hub.steps(1, 1) == 12
    assert hub.limit_active(1, 1)
    with pytest.raises(AgilisBusyError):
        hub.command(1, 1, "PR", 8)
    assert "1PR8" not in port.sent


def test_open_restores_the_front_panel_if_the_remote_mode_ack_is_lost(port: ScriptedPort) -> None:
    port.reply_with("AG-UC8 v2.2.1", "", "TE0")
    with pytest.raises(AgilisCommunicationError, match="no reply"):
        AgilisHub("test")
    assert port.sent == ["VE", "MR", "TE", "ML", "TE"]
    port.close.assert_called_once()


def test_rejected_stop_and_repeat_disposal_on_a_single_channel(port: ScriptedPort) -> None:
    port.reply_with("AG-UC2 v2.0.0", "TE0", "TE-5")
    hub = AgilisHub("test")
    with pytest.raises(AgilisCommandError, match="local mode"):
        hub.stop(1, 1)
    assert port.sent == ["VE", "MR", "TE", "1ST", "TE"]

    port.write.reset_mock()
    port.reply_with("TE-5", "TE0", "TE0")
    hub.dispose()
    hub.dispose()
    assert port.sent == ["1ST", "TE", "2ST", "TE", "ML", "TE"]
    port.close.assert_called_once()
