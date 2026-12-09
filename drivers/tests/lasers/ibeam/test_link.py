from unittest.mock import Mock

import pytest
from vxl_drivers.lasers.ibeam.link import IBeamError, IBeamSmartLink


@pytest.fixture
def serial_port(monkeypatch: pytest.MonkeyPatch) -> Mock:
    port = Mock(baudrate=115_200, in_waiting=0)
    port.read.return_value = b""
    port.read_until.return_value = b"CMD> "
    monkeypatch.setattr("vxl_drivers.serial.serial.Serial", Mock(return_value=port))
    return port


def test_prompt_echo_and_info_lines_do_not_contaminate_power(serial_port: Mock) -> None:
    link = IBeamSmartLink("fake")
    serial_port.read_until.return_value = b"sh pow\r\n%SYS-I-077, scaled\r\nPIC  = 002303 uW\r\nCMD> "
    assert link.measurement("sh pow", "mW") == pytest.approx(2.303)
    serial_port.read_until.return_value = b"\r\nTEMP = 025.0 C\r\nCMD> "
    with pytest.raises(IBeamError, match="expected mA"):
        link.measurement("sh cur", "mA")


def test_incomplete_frame_and_controller_refusal_are_distinct(serial_port: Mock) -> None:
    link = IBeamSmartLink("fake")
    serial_port.read_until.side_effect = [b"ON\r\n", b"\r\n%SYS-W-027, command unknown\r\nCMD> ", b"OFF\r\nCMD> "]
    with pytest.raises(IBeamError, match="prompt"):
        link.state("sta la")
    with pytest.raises(IBeamError, match="command unknown") as rejected:
        link.exchange("bogus")
    assert rejected.value.code == "W-027"
    assert not link.state("sta la")
