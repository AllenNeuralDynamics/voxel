import asyncio
from unittest.mock import Mock

import pytest
from rigup.config import RigConfig
from rigup.rig import Rig
from vxl_core.devices.axes.continuous.linear import LinearAxisHandle
from vxlib.issues import RemoteError


async def test_managed_axis_can_home_and_halt_a_second_home(monkeypatch: pytest.MonkeyPatch) -> None:
    port = Mock(baudrate=921_600, in_waiting=0)
    port.read.return_value = b""
    replies = {"VE": "AG-UC2 v2.0.0", "TE": "TE0", "1TP": "1TP0", "1TS": "1TS0", "PH": "PH0"}
    loop = asyncio.get_running_loop()
    seeking = asyncio.Event()
    hold_seek = False

    def write(data: bytes) -> int:
        cmd = data.decode().strip()
        if cmd == "1MV-3" and hold_seek:
            replies["1TS"] = "1TS3"
            loop.call_soon_threadsafe(seeking.set)
        elif cmd == "1MV-3":
            replies["PH"] = "PH1"
        elif cmd == "1PR100":
            replies["PH"] = "PH0"
        elif cmd == "1ST":
            replies["1TS"] = "1TS0"
        port.read_until.return_value = (replies.get(cmd, "") + "\r\n").encode()
        return len(data)

    port.write.side_effect = write
    monkeypatch.setattr("vxl_drivers.serial.serial.Serial", Mock(return_value=port))
    monkeypatch.setattr("vxl_drivers.axes.agilis._hub.COMMAND_GAP_S", 0.0)
    rig = Rig(
        RigConfig.model_validate(
            {
                "devices": {
                    "hub": {"target": "vxl_drivers.axes.agilis.AgilisHub", "init": {"port": "fake"}},
                    "x": {
                        "target": "vxl_drivers.axes.agilis.AgilisLinearAxis",
                        "init": {"hub": "hub", "step_size_um": [0.06, 0.048]},
                    },
                }
            }
        )
    )
    try:
        await rig.open()
        assert not rig.build_errors
        axis = LinearAxisHandle.wrap(rig.devices["x"])
        await axis.call("home")
        await axis.wait_until_still(timeout_s=2)
        assert await axis.fault.get() is None
        assert await axis.props.get_value("homed")

        hold_seek = True
        async with asyncio.timeout(2):
            await axis.call("home")
            await seeking.wait()
            assert await axis.is_moving.get()
            assert not await axis.props.get_value("homed")
            with pytest.raises(RemoteError, match="in progress"):
                await axis.move_to(1.0)
            await axis.halt()
            await axis.wait_until_still()
        assert "stopped" in str(await axis.fault.get())
        assert not await axis.props.get_value("homed")
        port.write.assert_any_call(b"1ST\r\n")
    finally:
        await rig.close()
    port.close.assert_called_once()
