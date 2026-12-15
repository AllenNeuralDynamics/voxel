import re
import threading
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

# A setting is read back by its query, as on the L6cc: `L6 CM 26.9` makes `L6 ?SC` answer 26.9.
_READBACK = {"P": "?SP", "CM": "?SC", "ACC": "?ACC", "TTL": "?TTL", "AM": "?AM", "L": "?L"}
_REFUSALS = ("????", "Bad Command", "Bad query", "Not authorized")


class Replies:
    """Answer each command from ``replies``, and keep what was written and on which thread.

    A test scripts only the replies it reads. A setting that is not refused is answered ``OK`` unless scripted, and
    its query then answers the new value. ``None`` sends no reply. The table opens with an LCX in L3 and an LBX in
    L6, the other slots empty, as the L6cc answered."""

    def __init__(self) -> None:
        self.replies: dict[str, str | None] = {f"L{n} INF?": "Not authorized" for n in range(1, 7)}
        self.replies |= {"L3 INF?": "Bad Command", "L3 ?HID": "539251.000", "L6 INF?": "LBX-405-180"}
        self.replies |= {"L6 ?MAXLP": "198.0", "L6 ?SP": "50.0"}
        self.computed: dict[str, Callable[[], str]] = {}
        """Queries answered from the other replies when asked, such as a laser's reading of its power."""
        self.late: dict[str, str] = {}
        """Commands the laser answers late, each once, as an LBX busy turning on: the combiner answers ``timeout10``,
        and the laser's reply comes 25 ms later. The combiner gives it as the reply to a command sent before then, and
        drops it after."""
        self._late: tuple[float, str] | None = None
        self.starting: dict[str, float] = {}
        """Until when each LBX is busy after ``L 1``: 0.6 ms per mW of its setpoint. A reply it gives by then is cut
        short, as ``.00`` for ``0.00``."""
        self.clock = 0.0
        """Seconds the port and the hub have waited: a read that finds nothing waits out the port's timeout."""
        self.writes: list[tuple[str, str]] = []
        self._pending = b""
        self.port = Mock(in_waiting=0, is_open=True, timeout=1.0, baudrate=9600)
        self.port.read.side_effect = self._wait
        self.port.write.side_effect = self._write
        self.port.read_until.side_effect = lambda *_args, **_kwargs: self._pending

    @property
    def commands(self) -> list[str]:
        return [command for command, _ in self.writes]

    def _write(self, payload: bytes) -> int:
        command = payload.decode("ascii").removesuffix("\r")
        self.writes.append((command, threading.current_thread().name))
        prefix, _, rest = command.partition(" ")
        if rest == "L 1" and self.replies.get(f"{prefix} ?L", "0") == "0" and self._is_lbx(prefix):
            self.starting[prefix] = self.clock + 0.0006 * float(self.replies[f"{prefix} ?SP"] or 0)
        reply = self._answer(command)
        if reply and rest not in ("L 0", "L 1", "?L") and self.clock < self.starting.get(prefix, 0):
            reply = reply[1:]
        if self._late is not None:
            (due, late), self._late = self._late, None
            if self.clock < due:
                reply = late
        if command in self.late:
            reply, self._late = "timeout10", (self.clock + 0.025, self.late.pop(command))
        self._pending = b"" if reply is None else f"{reply}\r\n".encode()
        return len(payload)

    def _wait(self, *_args: object) -> bytes:
        self.clock += self.port.timeout
        return b""

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def _is_lbx(self, prefix: str) -> bool:
        return (self.replies.get(f"{prefix} INF?") or "").startswith("LBX")

    def _answer(self, command: str) -> str | None:
        if command in self.computed:
            return self.computed[command]()
        setting = re.fullmatch(r"(L\d) (\w+) (\S+)", command)
        combiner = re.fullmatch(r"(TTL|AM|PL)(\d) (\S+)", command)
        if not setting and not combiner:
            return self.replies[command]  # an unscripted query fails the test
        reply = self.replies.get(command, "OK")
        if reply in _REFUSALS:
            return reply
        if setting and setting[2] in _READBACK:
            self.replies[f"{setting[1]} {_READBACK[setting[2]]}"] = setting[3]
        elif combiner:
            key = f"{combiner[1]}{combiner[2]}"
            self.replies[f"?{key}"] = combiner[3] if combiner[1] == "PL" else f"{key}={combiner[3]}"
        return reply


@pytest.fixture
def combiner(monkeypatch: pytest.MonkeyPatch) -> Replies:
    replies = Replies()
    monkeypatch.setattr("vxl_drivers.serial.serial.Serial", Mock(return_value=replies.port))
    monkeypatch.setattr("vxl_drivers.lasers.oxxius.hub.sleep", replies.sleep)
    monkeypatch.setattr("vxl_drivers.lasers.oxxius.hub.monotonic", lambda: replies.clock)
    return replies
