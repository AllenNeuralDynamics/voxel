import io
import re
import sys
from math import exp
from pathlib import Path

import pytest
from rich_toolkit.progress import Progress
from vxl_drivers import bench
from vxl_drivers.lasers.oxxius import calibrate
from vxl_drivers.lasers.oxxius.calibrate import Point, Sweep, measure, read_raw, tabulate
from vxl_drivers.lasers.oxxius.hub import OxxiusHub
from vxlib.files import YamlDocument

from vxlib import cli

from .conftest import Replies

# The settings the driver leaves an LBX in, in digital control: current regulation and TTL on, emission off.
AS_FOUND = {"?L": "0", "?ACC": "1", "?TTL": "1", "?AM": "0", "?SC": "26"}


class Clock:
    """Time that passes only while the command waits, and while a laser reads its power: `reading_s` each."""

    def __init__(self) -> None:
        self.now = 0.0
        self.reading_s = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(calibrate, "sleep", clock.sleep)
    monkeypatch.setattr(calibrate, "monotonic", clock.monotonic)
    monkeypatch.setattr(bench, "monotonic", clock.monotonic)
    return clock


def lbx(combiner: Replies, clock: Clock, prefix: str, model: str) -> None:
    """An LBX in ``prefix``, as the driver leaves it. While it emits it reads 0.3 mW up to a threshold of 10 %, then
    2 mW for each percent above it."""
    combiner.replies |= {f"{prefix} INF?": model, f"{prefix} ?MAXLP": "198.0", f"{prefix} ?SP": "50.0"}
    combiner.replies |= {f"{prefix} {query}": value for query, value in AS_FOUND.items()}

    def reading() -> str:
        clock.sleep(clock.reading_s)
        if combiner.replies[f"{prefix} ?L"] != "1":
            return "0.0"
        current = float(combiner.replies[f"{prefix} ?SC"] or 0)
        return str(0.3 if current <= 10 else 2 * (current - 10))

    combiner.computed[f"{prefix} ?P"] = reading


def slot(combiner: Replies, prefix: str = "L6") -> dict[str, str | None]:
    return {query: combiner.replies[f"{prefix} {query}"] for query in AS_FOUND}


@pytest.fixture
def hub(combiner: Replies, clock: Clock) -> OxxiusHub:
    lbx(combiner, clock, "L6", "LBX-405-180")
    hub = OxxiusHub("oxx", "COM4")
    hub.reserve("L6", "calibrate", family="LBX")
    return hub


def quick(to_percent: int) -> Sweep:
    return Sweep(to_percent=to_percent, settle_s=0, samples=3)


# === measuring ===


def test_a_sweep_reads_each_current_from_0_then_puts_the_slot_back(hub: OxxiusHub, combiner: Replies) -> None:
    points = measure(hub, "L6", quick(15), io.StringIO())

    assert [point.current_percent for point in points] == list(range(16))
    assert [point.power_mw for point in points] == [0.3] * 11 + [2, 4, 6, 8, 10]
    assert combiner.commands.index("L6 CM 0") < combiner.commands.index("L6 L 1")  # not at the 26 % it was left at
    assert slot(combiner) == AS_FOUND


@pytest.mark.parametrize(("stop", "raised"), [("interlock", RuntimeError), ("ctrl-c", KeyboardInterrupt)])
def test_a_sweep_that_stops_turns_the_laser_off_and_puts_the_slot_back(
    hub: OxxiusHub, combiner: Replies, monkeypatch: pytest.MonkeyPatch, stop: str, raised: type[BaseException]
) -> None:
    def settle(_seconds: float) -> None:
        if float(combiner.replies["L6 ?SC"] or 0) >= 20:
            if stop == "ctrl-c":
                raise KeyboardInterrupt
            combiner.replies["L6 ?L"] = "0"  # the interlock opened

    monkeypatch.setattr(calibrate, "sleep", settle)
    readings = io.StringIO()

    with pytest.raises(raised):
        measure(hub, "L6", quick(30), readings)

    assert slot(combiner) == AS_FOUND
    assert [point.current_percent for point in read_raw(io.StringIO(readings.getvalue()))] == list(range(20))


def test_a_saved_run_reads_back_as_it_was_measured(hub: OxxiusHub) -> None:
    readings = io.StringIO()

    points = measure(hub, "L6", quick(15), readings)

    assert read_raw(io.StringIO(readings.getvalue())) == points


def test_a_run_that_also_read_a_meter_reads_back_the_lasers_readings() -> None:
    """Runs from before the table came from the laser's reading kept a meter's too, and a row with emission off."""
    old = "current_percent,sample,meter_mw,laser_mw\n,0,0.0002,\n15,0,1.73,3.2\n15,1,1.74,3.2\n16,0,2.69,5.1\n"

    assert read_raw(io.StringIO(old)) == (Point(15, 3.2), Point(16, 5.1))


# === the table ===


def line(*currents: float, bump: dict[float, float] | None = None) -> tuple[Point, ...]:
    """The fake LBX's readings at ``currents``, plus any ``bump`` in mW at a current."""
    bump = bump or {}
    return tuple(Point(c, (0.3 if c <= 10 else 2 * (c - 10)) + bump.get(c, 0)) for c in currents)


def test_a_straight_line_needs_only_its_ends() -> None:
    made = tabulate(line(*range(99), 98.5))

    assert made.calibration.points == ((11, 2), (98.5, 177))
    assert made.calibration.domain == (11, 98.5)
    assert made.power_mw == pytest.approx((2, 177))
    assert made.worst_percent == pytest.approx(0)


def test_a_short_sweep_starts_its_table_at_the_threshold_too() -> None:
    """Below its threshold an LBX-488-200 read 0.3 mW, which is over 1 % of the most a short sweep reaches."""
    assert tabulate(line(*range(14))).calibration.domain == (11, 13)


def test_a_table_follows_a_bend_to_within_its_tolerance() -> None:
    bent = tuple(Point(c, 0.3 if c <= 10 else 100 * (1 - exp(-(c - 10) / 40))) for c in range(101))

    made = tabulate(bent)

    assert made.worst_percent <= (calibrate.TOLERANCE + 0.0005) * 100  # and the powers rounded to 4 digits
    assert len(made.calibration.points) < 90 / 3  # of the 90 currents measured above the threshold


def test_a_table_keeps_a_kink_it_cannot_smooth_over() -> None:
    made = tabulate(line(*range(101), bump={22: 0.5}))

    assert (22, 24.5) in made.calibration.points
    assert made.worst_percent == pytest.approx(0)


def test_a_power_that_does_not_rise_has_no_table() -> None:
    with pytest.raises(ValueError, match="does not rise at 30 %"):
        tabulate(line(*range(0, 101, 5), bump={30: -10}))


def test_a_laser_that_never_lased_has_no_table() -> None:
    with pytest.raises(ValueError, match="did not lase"):
        tabulate(line(0, 5, 10))


# === the command ===

RIG = """\
devices:
  oxx:
    target: vxl_drivers.lasers.oxxius.hub.OxxiusHub
    init: {port: COM4}
  l405:
    target: vxl_drivers.lasers.oxxius.lbx.OxxiusLBXLaser
    init: {hub: oxx, prefix: L6, wavelength: 405}
  l488:
    target: vxl_drivers.lasers.oxxius.lbx.OxxiusLBXLaser
    init:
      hub: oxx
      prefix: L5
      wavelength: 488
"""


def ran(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str | Path) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", [calibrate.PROGRAM, *map(str, args)])
    monkeypatch.setattr(cli, "LOGO", ())  # whether the blocks show depends on the console's encoding
    monkeypatch.setattr(cli.MARK, "title", None)
    monkeypatch.setattr(cli.MARK, "version", "")  # App.run sets both
    with pytest.raises(SystemExit) as stop:
        calibrate.app.run()
    out, err = capsys.readouterr()
    assert isinstance(stop.value.code, int)
    return stop.value.code, out + err


@pytest.fixture
def rig(tmp_path: Path, combiner: Replies, clock: Clock) -> Path:
    """A rig file with an LBX in L6 and another in L5, on a combiner that holds them."""
    lbx(combiner, clock, "L6", "LBX-405-180")
    lbx(combiner, clock, "L5", "LBX-488-200")
    path = tmp_path / "bench" / "rig.yaml"
    path.parent.mkdir()
    path.write_text(RIG)
    return path


@pytest.fixture
def person(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Someone at a terminal who says Yes: the questions asked."""
    asked: list[str] = []
    monkeypatch.setattr(calibrate.cli, "interactive", lambda: True)
    monkeypatch.setattr(calibrate.cli, "confirm", lambda _ui, label, *_: asked.append(label) or True)
    return asked


def emitting_at_once(combiner: Replies) -> int:
    """The most lasers that were on at the same time."""
    on: set[str] = set()
    most = 0
    for command in combiner.commands:
        if switched := re.fullmatch(r"(L\d) L ([01])", command):
            (on.add if switched[2] == "1" else on.discard)(switched[1])
            most = max(most, len(on))
    return most


def test_without_a_terminal_nothing_is_asked_and_nothing_emits(
    rig: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], combiner: Replies, person: list[str]
) -> None:
    monkeypatch.setattr(calibrate.cli, "interactive", lambda: False)

    code, printed = ran(monkeypatch, capsys, rig)

    assert code == 2
    assert "Run it in a terminal" in printed
    assert person == []
    assert combiner.writes == []
    assert not (rig.parent / "calibrations").exists()


def test_a_person_who_says_the_beam_path_is_not_safe_leaves_the_lasers_as_they_were(
    rig: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], combiner: Replies, person: list[str]
) -> None:
    monkeypatch.setattr(calibrate.cli, "confirm", lambda _ui, label, *_: person.append(label) and False)

    code, printed = ran(monkeypatch, capsys, rig)

    assert code == 0, printed
    assert person == ["l405 then l488 will emit at 0 to 100 %, for about 7 min. Is the beam path safe?"]
    assert emitting_at_once(combiner) == 0
    assert slot(combiner, "L6") == slot(combiner, "L5") == AS_FOUND
    assert not (rig.parent / "calibrations").exists()


def test_a_laser_that_is_not_an_lbx_in_the_rig_is_refused(
    rig: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], combiner: Replies, person: list[str]
) -> None:
    code, printed = ran(monkeypatch, capsys, rig, "l561")

    assert code == 2
    assert "No LBX laser 'l561' in rig.yaml" in printed
    assert "rig.yaml has l405, l488" in printed
    assert person == []
    assert combiner.writes == []


@pytest.mark.usefixtures("person")
def test_every_lbx_in_the_rig_is_measured_one_after_another(
    rig: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], combiner: Replies
) -> None:
    code, printed = ran(monkeypatch, capsys, rig, "--to", "30")

    assert code == 0, printed
    [run] = (rig.parent / "calibrations").iterdir()
    assert sorted(path.name for path in run.iterdir()) == ["l405.csv", "l405.yaml", "l488.csv", "l488.yaml"]
    for laser in ("l405", "l488"):
        assert YamlDocument.read(run / f"{laser}.yaml").data["current_calibration"]["points"] == [[11, 2], [30, 40]]
    assert emitting_at_once(combiner) == 1
    assert slot(combiner, "L6") == slot(combiner, "L5") == AS_FOUND


def test_a_laser_that_fails_stops_the_run_and_keeps_the_lasers_before_it(
    rig: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], combiner: Replies, clock: Clock
) -> None:
    def settle(seconds: float) -> None:
        clock.sleep(seconds)
        if combiner.replies["L5 ?L"] == "1" and float(combiner.replies["L5 ?SC"] or 0) >= 20:
            combiner.replies["L5 ?L"] = "0"  # its interlock opened

    monkeypatch.setattr(calibrate.cli, "interactive", lambda: True)
    monkeypatch.setattr(calibrate.cli, "confirm", lambda *_: True)
    monkeypatch.setattr(calibrate, "sleep", settle)

    code, printed = ran(monkeypatch, capsys, rig, "--to", "30")

    assert code == 1
    assert "l488: emission stopped at 20 %: check the laser's key and interlock" in printed
    [run] = (rig.parent / "calibrations").iterdir()
    assert sorted(path.name for path in run.iterdir()) == ["l405.csv", "l405.yaml", "l488.csv"]
    assert slot(combiner, "L6") == slot(combiner, "L5") == AS_FOUND


def test_the_safety_question_says_how_long_the_lasers_will_emit_with_their_readings(
    rig: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], clock: Clock, person: list[str]
) -> None:
    """On an LBX-488-200 a step took 2.2 s, of which 0.2 s was readings, and a slower port or meter takes longer."""
    clock.reading_s = 0.25

    code, printed = ran(monkeypatch, capsys, rig, "l405", "--to", "30")

    assert code == 0, printed
    # 31 steps of 2 s and 10 readings of 0.25 s: 140 s
    assert person == ["l405 will emit at 0 to 30 %, for about 2 min. Is the beam path safe?"]


def shown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    """What a progress shows each time its message changes: the message, the words after its bar, with the clock
    time as HH:MM, and its hint."""
    lines: list[tuple[str, str, str]] = []
    log = Progress.log

    def show(progress: Progress, line: str, end: str = "\n") -> None:
        _, words = progress.metadata["bar"]()
        lines.append((line, re.sub(r"\d\d:\d\d", "HH:MM", words), progress.metadata["detail"]))
        log(progress, line, end)

    monkeypatch.setattr(Progress, "log", show)
    return lines


@pytest.mark.usefixtures("person")
def test_the_progress_counts_down_as_the_sweep_goes_and_says_how_to_stop(
    rig: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], clock: Clock
) -> None:
    """The time left starts from the estimate made before the sweep, then follows the sweep's own steps: here the
    readings take 0.25 s once it starts, so its 2 s steps take 4.5 s."""
    monkeypatch.setattr(calibrate.cli, "confirm", lambda *_: setattr(clock, "reading_s", 0.25) or True)
    lines = shown(monkeypatch)

    code, printed = ran(monkeypatch, capsys, rig, "l405", "--to", "30")

    assert code == 0, printed
    assert lines[0] == ("l405 0 %: 0.3 mW", "1/31, ends HH:MM (60 s)", "Ctrl+C turns l405 off")
    assert lines[20] == ("l405 20 %: 20 mW", "21/31, ends HH:MM (45 s)", "Ctrl+C turns l405 off")


@pytest.mark.usefixtures("person")
def test_a_run_saves_each_table_by_the_rig_indented_as_its_init(
    rig: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    code, printed = ran(monkeypatch, capsys, rig, "l488", "--to", "30")

    assert code == 0, printed
    [run] = (rig.parent / "calibrations").iterdir()
    saved = (run / "l488.yaml").read_text()
    assert saved.startswith("# l488: L5, LBX-488-200, measured ")
    assert "\n      current_calibration:  # the laser's reading, measured " in saved
    table = YamlDocument.read(run / "l488.yaml").data["current_calibration"]
    assert table["kind"] == "piecewise_linear"
    assert table["domain"] == [11, 30]
    assert table["points"] == [[11, 2], [30, 40]]
