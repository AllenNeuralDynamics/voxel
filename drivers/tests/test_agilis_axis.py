"""The Agilis hub and linear axis against a fake AG-UC8 that speaks its serial protocol and moves fake stages."""

import re
import time
from dataclasses import dataclass, field

import pytest
import vxl_drivers.serial
from vxl_drivers.axes.agilis import (
    AgilisAxisAlreadyReservedError,
    AgilisBusyError,
    AgilisCommandError,
    AgilisHub,
    AgilisLinearAxis,
)

from vxl.devices.axes.continuous.linear import LinearAxisController

TRAVEL_UM = 12_000.0
FORWARD_UM, BACKWARD_UM = 0.06, 0.048  # the fake stage's true step sizes: forward and backward differ


@dataclass
class _Stage:
    """1 actuator: a stage between 2 limit switches, at ``um`` from the lower one."""

    um: float = 5_000.0
    count: int = 0
    state: int = 0
    amplitude: tuple[int, int] = (16, 16)

    @property
    def limit(self) -> bool:
        return self.um <= 0.0 or self.um >= TRAVEL_UM

    def step(self, steps: int) -> None:
        """Move ``steps``, stopping at a limit switch, and count the steps made."""
        size = FORWARD_UM if steps > 0 else BACKWARD_UM
        target = min(TRAVEL_UM, max(0.0, self.um + steps * size))
        made = round((target - self.um) / size)
        self.um, self.count = target, self.count + made


@dataclass
class FakeAgilis:
    """An AG-UC8 (or AG-UC2) behind a fake serial port. With ``hold``, a move stays in progress until :meth:`finish`."""

    firmware: str = "AG-UC8 v2.2.1"
    remote: bool = False
    channel: int = 1
    error: int = 0
    hold: bool = False
    stages: dict[tuple[int, int], _Stage] = field(default_factory=dict)
    sent: list[str] = field(default_factory=list)
    _replies: list[bytes] = field(default_factory=list)
    _pending: dict[tuple[int, int], tuple[str, int]] = field(default_factory=dict)

    def stage(self, channel: int, axis: int) -> _Stage:
        return self.stages.setdefault((channel, axis), _Stage())

    def finish(self) -> None:
        for key, (verb, value) in list(self._pending.items()):
            self._apply(self.stages[key], verb, value)
            self.stages[key].state = 0
        self._pending.clear()

    # -- the serial port ---------------------------------------------------------------------------------------------

    def write(self, data: bytes) -> int:
        self._handle(data.decode("ascii").strip())
        return len(data)

    def read_until(self, terminator: bytes = b"\r\n") -> bytes:
        del terminator
        return self._replies.pop(0) if self._replies else b""

    def read(self, size: int = 1) -> bytes:
        del size
        return b""

    def reset_input_buffer(self) -> None:
        self._replies.clear()

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    in_waiting = 0
    is_open = True
    port = "COMFAKE"
    baudrate = 921_600
    timeout: float | None = 1.0

    # -- the controller ----------------------------------------------------------------------------------------------

    def _reply(self, text: str) -> None:
        self._replies.append(text.encode("ascii") + b"\r\n")

    def _handle(self, cmd: str) -> None:
        self.sent.append(cmd)
        m = re.fullmatch(r"(\d?)([A-Z]{2})(.*)", cmd)
        assert m is not None, cmd
        axis, verb, arg = int(m.group(1) or 0), m.group(2), m.group(3)
        self.error = 0
        if verb == "VE":
            self._reply(self.firmware)
        elif verb == "TE":
            self._reply("TE0")  # TE reports the previous command's error, then clears it
            self._replies[-1] = f"TE{self._last_error}".encode() + b"\r\n"
            self._last_error = 0
            return
        elif verb == "MR":
            self.remote = True
        elif verb == "ML":
            self.remote = False
        elif verb == "CC":
            if "UC8" not in self.firmware:
                self.error = -1
            elif any(self.stage(self.channel, a).state for a in (1, 2)):
                self.error = -6
            else:
                self.channel = int(arg)
        elif verb == "PH":
            self._reply(f"PH{sum(a for a in (1, 2) if self.stage(self.channel, a).limit)}")
        elif verb == "TS":
            self._reply(f"{axis}TS{self.stage(self.channel, axis).state}")
        elif verb == "TP":
            self._reply(f"{axis}TP{self.stage(self.channel, axis).count}")
        elif verb == "ZP":
            self.stage(self.channel, axis).count = 0
        elif verb == "ST":
            self._pending.pop((self.channel, axis), None)
            self.stage(self.channel, axis).state = 0
        elif verb == "SU":
            st = self.stage(self.channel, axis)
            if arg in ("+?", "-?"):
                self._reply(f"{axis}SU{'' if arg[0] == '+' else '-'}{st.amplitude[arg[0] == '-']}")
            else:
                value = int(arg)
                st.amplitude = (value, st.amplitude[1]) if value > 0 else (st.amplitude[0], -value)
        elif verb in ("PR", "MV"):
            st = self.stage(self.channel, axis)
            if not self.remote:
                self.error = -5
            elif st.state:
                self.error = -6
            elif self.hold:
                st.state = 1 if verb == "PR" else 3
                self._pending[(self.channel, axis)] = (verb, int(arg))
            else:
                self._apply(st, verb, int(arg))
        else:
            self.error = -1
        self._last_error = self.error

    _last_error: int = 0

    @staticmethod
    def _apply(st: _Stage, verb: str, value: int) -> None:
        if verb == "PR":
            st.step(value)
        elif not st.limit:  # MV: no motion while a limit switch is closed (Newport's manual)
            st.step(10**9 if value > 0 else -(10**9))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeAgilis:
    controller = FakeAgilis()
    monkeypatch.setattr(vxl_drivers.serial.serial, "Serial", lambda **_: controller)
    monkeypatch.setattr("vxl_drivers.axes.agilis._hub.COMMAND_GAP_S", 0.0)
    monkeypatch.setattr("vxl_drivers.axes.agilis._axis._POLL_S", 0.001)
    return controller


@pytest.fixture
def hub(fake: FakeAgilis) -> AgilisHub:
    del fake
    return AgilisHub("COMFAKE")


def _homed(axis: AgilisLinearAxis) -> AgilisLinearAxis:
    axis.home(wait=True, timeout_s=5.0)
    return axis


def test_the_hub_takes_remote_mode_and_knows_its_channels(fake: FakeAgilis, hub: AgilisHub) -> None:
    assert fake.remote
    assert hub.channels == 4
    assert hub.firmware == "AG-UC8 v2.2.1"
    hub.dispose()
    assert not fake.remote  # the front panel is given back


def test_an_ag_uc2_has_1_channel_and_never_gets_cc(fake: FakeAgilis) -> None:
    fake.firmware = "AG-UC2 v2.0.0"
    hub = AgilisHub("COMFAKE")
    axis = AgilisLinearAxis("z", hub=hub, axis=2)
    assert hub.channels == 1
    assert not any(c.startswith("CC") for c in fake.sent)
    with pytest.raises(ValueError, match=r"channels 1\.\.1"):
        AgilisLinearAxis("y", hub=hub, channel=2)
    axis.dispose()


def test_it_is_not_ready_until_homed(hub: AgilisHub) -> None:
    axis = AgilisLinearAxis("x", hub=hub, channel=2)
    assert axis.fault == "not homed: home it after power-on"
    assert not axis.homed
    with pytest.raises(RuntimeError, match="not homed"):
        axis.move_to(100.0)


def test_home_measures_both_step_sizes_and_sets_zero_above_the_lower_switch(fake: FakeAgilis, hub: AgilisHub) -> None:
    axis = _homed(AgilisLinearAxis("x", hub=hub, channel=3))
    fwd, back = axis.step_size_um
    assert fwd == pytest.approx(FORWARD_UM, rel=0.02)
    assert back == pytest.approx(BACKWARD_UM, rel=0.02)
    assert axis.fault is None
    assert axis.homed
    assert axis.position == 0.0
    stage = fake.stage(3, 1)
    assert stage.um == pytest.approx(100 * FORWARD_UM)
    assert not stage.limit
    assert axis.limits.high == pytest.approx(TRAVEL_UM - 100 * (fwd + back))
    assert axis.speed == pytest.approx(666.0 * fwd)
    assert [c for c in fake.sent if "MV" in c] == ["1MV-3", "1MV4", "1MV-4"]


@pytest.mark.parametrize("start_um", [0.0, TRAVEL_UM])
def test_home_starts_from_either_limit_switch(fake: FakeAgilis, hub: AgilisHub, start_um: float) -> None:
    fake.stage(1, 1).um = start_um
    axis = _homed(AgilisLinearAxis("x", hub=hub, step_size_um=(FORWARD_UM, BACKWARD_UM)))
    assert axis.fault is None
    assert fake.stage(1, 1).um == pytest.approx(100 * FORWARD_UM)


def test_moves_land_where_they_are_told_in_both_directions(fake: FakeAgilis, hub: AgilisHub) -> None:
    axis = _homed(AgilisLinearAxis("x", hub=hub))
    zero_um = fake.stage(1, 1).um
    for target in (1_000.0, 250.0, 7_300.5, 0.0):
        axis.move_to(target)
        assert not axis.is_moving
        assert axis.position == pytest.approx(target, abs=FORWARD_UM)
        assert fake.stage(1, 1).um - zero_um == pytest.approx(target, abs=2 * FORWARD_UM)


def test_a_known_step_size_skips_the_measurement(fake: FakeAgilis, hub: AgilisHub) -> None:
    axis = _homed(AgilisLinearAxis("x", hub=hub, step_size_um=(FORWARD_UM, BACKWARD_UM), step_amplitude=20))
    assert [c for c in fake.sent if "MV" in c] == ["1MV-3"]
    assert axis.step_amplitude == 20
    assert axis.fault is None
    axis.step_amplitude = 30  # a new amplitude makes the step size unknown
    assert axis.fault is not None
    assert "measure" in axis.fault


def test_while_one_channel_moves_the_others_read_their_last_state(fake: FakeAgilis, hub: AgilisHub) -> None:
    a = _homed(AgilisLinearAxis("a", hub=hub, channel=1))
    b = _homed(AgilisLinearAxis("b", hub=hub, channel=2))
    b.move_to(500.0)
    fake.hold = True
    a.move_to(800.0)
    assert a.is_moving
    assert a.scan_state == "idle"
    assert not b.is_moving
    assert b.position == pytest.approx(500.0, abs=FORWARD_UM)
    with pytest.raises(AgilisBusyError):
        b.move_to(0.0)
    fake.finish()
    fake.hold = False
    b.move_to(0.0)  # channel 1 is still now: channel 2 can be selected
    assert b.position == pytest.approx(0.0, abs=FORWARD_UM)


def test_halt_stops_a_move_and_ends_homing(fake: FakeAgilis, hub: AgilisHub) -> None:
    axis = AgilisLinearAxis("x", hub=hub)
    fake.hold = True
    axis.home()
    deadline = time.monotonic() + 2
    while fake.stage(1, 1).state == 0 and time.monotonic() < deadline:
        time.sleep(0.001)
    axis.halt()
    assert axis._homing is not None
    axis._homing.join(timeout=2.0)
    assert axis.fault == "homing failed: stopped"
    assert "1ST" in fake.sent
    assert not axis.homed


def test_a_closed_limit_switch_is_a_fault(fake: FakeAgilis, hub: AgilisHub) -> None:
    axis = _homed(AgilisLinearAxis("x", hub=hub, step_size_um=(FORWARD_UM, BACKWARD_UM)))
    fake.stage(1, 1).um = TRAVEL_UM
    assert axis.fault == "limit switch closed"


def test_an_axis_has_1_owner_and_refusals_raise(fake: FakeAgilis, hub: AgilisHub) -> None:
    axis = AgilisLinearAxis("x", hub=hub, channel=4, axis=2)
    with pytest.raises(AgilisAxisAlreadyReservedError):
        AgilisLinearAxis("x2", hub=hub, channel=4, axis=2)
    fake.remote = False  # someone pressed the front panel into local mode
    with pytest.raises(AgilisCommandError, match="local mode"):
        hub.command(4, 2, "PR", 10)
    axis.dispose()
    AgilisLinearAxis("x3", hub=hub, channel=4, axis=2)  # released by dispose


def test_it_cannot_scan(hub: AgilisHub) -> None:
    axis = AgilisLinearAxis("x", hub=hub)
    assert axis.abilities == []
    assert axis.pins == []
    with pytest.raises(NotImplementedError):
        axis.arm_steps(1.0, 2, "ttl_in")
    speed = axis.speed
    axis.speed = 1.0  # rigup keeps a set value inside the range, which is the 1 fixed speed
    assert axis.speed == pytest.approx(speed)


async def test_a_rig_refuses_moves_until_homed_and_outside_the_limits(fake: FakeAgilis, hub: AgilisHub) -> None:
    unhomed = LinearAxisController(AgilisLinearAxis("y", hub=hub, channel=2))
    with pytest.raises(RuntimeError, match="not homed"):
        (await unhomed.execute("move_to", 100.0)).unwrap()
    axis = _homed(AgilisLinearAxis("x", hub=hub, step_size_um=(FORWARD_UM, BACKWARD_UM)))
    zero_um = fake.stage(1, 1).um
    rig = LinearAxisController(axis)
    (await rig.execute("move_to", 1_500.0)).unwrap()
    assert fake.stage(1, 1).um - zero_um == pytest.approx(1_500.0, abs=2 * FORWARD_UM)
    with pytest.raises(RuntimeError, match="cannot reach"):  # rigup re-raises a refusal as RuntimeError
        (await rig.execute("move_to", 20_000.0)).unwrap()
