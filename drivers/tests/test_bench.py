import re

import pytest
from vxl_drivers import bench


def test_the_time_left_runs_down_between_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    """A progress's bar asks the countdown each time it is drawn, so the time left falls during a step, not only at
    its end."""
    now = [0.0]
    monkeypatch.setattr(bench, "monotonic", lambda: now[0])
    run = bench.Countdown(steps=101, step_s=1)
    run.count()

    now[0] += 40
    fraction, words = run()

    assert fraction == 1 / 101
    assert re.fullmatch(r"1/101, ends \d\d:\d\d \(60 s\)", words)
