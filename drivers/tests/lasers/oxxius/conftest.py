import re
import threading
from unittest.mock import Mock

import pytest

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
        self.writes: list[tuple[str, str]] = []
        self._pending = b""
        self.port = Mock(in_waiting=0, is_open=True, timeout=1.0, baudrate=9600)
        self.port.read.return_value = b""
        self.port.write.side_effect = self._write
        self.port.read_until.side_effect = lambda *_args, **_kwargs: self._pending

    @property
    def commands(self) -> list[str]:
        return [command for command, _ in self.writes]

    def _write(self, payload: bytes) -> int:
        command = payload.decode("ascii").removesuffix("\r")
        self.writes.append((command, threading.current_thread().name))
        reply = self._answer(command)
        self._pending = b"" if reply is None else f"{reply}\r\n".encode()
        return len(payload)

    def _answer(self, command: str) -> str | None:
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
    return replies
