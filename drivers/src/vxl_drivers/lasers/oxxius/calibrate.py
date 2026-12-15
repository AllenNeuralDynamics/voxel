"""vxl-calibrate-lbx: measure each Oxxius LBX laser's own power reading against its current, as its
``current_calibration``.

    vxl-calibrate-lbx rig.yaml               # every LBX in the rig, one after another
    vxl-calibrate-lbx rig.yaml l488 --to 30  # only l488, up to 30 % current

Each run saves <id>.csv, the readings, and <id>.yaml, the table to paste into the laser's init, in
calibrations/<time>/ next to the rig file. ``tabulate(read_raw(file))`` makes a table again from a readings file."""

import csv
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from statistics import fmean
from time import monotonic, sleep
from typing import Annotated, TextIO

import typer
from rich_toolkit import RichToolkit
from vxlib.calibration import PiecewiseLinearCalibration

from rigup import RigConfig
from vxl_drivers import bench
from vxl_drivers.lasers.oxxius.hub import Cmd, OxxiusError, OxxiusHub, Query
from vxl_drivers.lasers.oxxius.lbx import OxxiusLBXLaser, calibration_limits
from vxlib import cli

PROGRAM = "vxl-calibrate-lbx"

COLUMNS = ("current_percent", "sample", "laser_mw")
"""A readings file: 1 row for each reading of the laser's power."""

LASING_MW = 1.0
"""Below its threshold the laser reads a few tenths of a mW. An LBX-488-200 read 0.3 mW at 14 %, where a meter at the
fiber already saw it lase, and 3.2 mW at 15 %. Readings under 1 mW are taken as below the threshold, and the table
starts at the first current that reads more."""

TOLERANCE = 0.002
"""The table's lines pass within 0.2 % of the reading at every current measured, before its powers are rounded to 4
digits. Near the threshold, where the reading's 0.1 mW steps are larger than that, the table keeps every current."""


@dataclass(frozen=True)
class Sweep:
    """The currents to measure, 0 to ``to_percent`` of the laser's nominal current in 1 % steps, and how to measure
    each. There is no warm-up: two sweeps of an LBX-488-200 read the same at every current, to the reading's 0.1 mW."""

    to_percent: int = 100
    settle_s: float = 2
    """The wait after each change of current, before the first reading."""
    samples: int = 10

    @property
    def steps(self) -> int:
        return self.to_percent + 1


@dataclass(frozen=True)
class Point:
    current_percent: float
    power_mw: float
    """The laser's mean reading of its power at that current."""


# === measuring ===


def measure(
    hub: OxxiusHub, prefix: str, sweep: Sweep, readings: TextIO, progress: Callable[[Point], None] = lambda _: None
) -> tuple[Point, ...]:
    """Run ``sweep`` on the slot ``prefix``, which the caller has reserved. Each reading is written to ``readings`` as
    it is taken, and ``progress`` gets each point."""
    writer = csv.writer(readings)
    writer.writerow(COLUMNS)
    found = _Slot.read(hub, prefix)
    points: list[Point] = []
    try:
        hub.set_emission(prefix, False)
        hub.set_flag(prefix, Cmd.DIGITAL, Query.DIGITAL, False)
        hub.set_flag(prefix, Cmd.ANALOG, Query.ANALOG, False)
        hub.set_flag(prefix, Cmd.CURRENT_CONTROL, Query.CURRENT_CONTROL, True)
        hub.set_number(prefix, Cmd.CURRENT, Query.CURRENT_SETPOINT, 0)
        hub.set_emission(prefix, True)
        for current in range(sweep.steps):
            hub.set_number(prefix, Cmd.CURRENT, Query.CURRENT_SETPOINT, current)
            sleep(sweep.settle_s)
            if not hub.emission(prefix):
                raise RuntimeError(f"emission stopped at {current} %: check the laser's key and interlock")
            powers = [hub.number(prefix, Query.POWER) for _ in range(sweep.samples)]
            writer.writerows((current, sample, power) for sample, power in enumerate(powers))
            readings.flush()
            points.append(Point(current, fmean(powers)))
            progress(points[-1])
    finally:
        found.restore(hub, prefix)
    return tuple(points)


def read_raw(readings: Iterable[str]) -> tuple[Point, ...]:
    """A run's points from its readings file, as `measure` returned them. Files from runs that also read a power meter
    keep its readings in another column, and rows without a current, taken with emission off: both are skipped."""
    powers: dict[float, list[float]] = {}
    for row in csv.DictReader(readings):
        if row["current_percent"]:
            powers.setdefault(float(row["current_percent"]), []).append(float(row["laser_mw"]))
    return tuple(Point(current, fmean(values)) for current, values in powers.items())


@dataclass(frozen=True)
class _Slot:
    """A slot's settings, to put back after a sweep."""

    current_control: bool
    digital: bool
    analog: bool
    current_percent: float

    @classmethod
    def read(cls, hub: OxxiusHub, prefix: str) -> "_Slot":
        current_control, digital, analog = hub.flags(prefix, Query.CURRENT_CONTROL, Query.DIGITAL, Query.ANALOG)
        return cls(current_control, digital, analog, hub.number(prefix, Query.CURRENT_SETPOINT))

    def restore(self, hub: OxxiusHub, prefix: str) -> None:
        """Emission off first, so a failure to put the rest back cannot leave the laser on. The inputs go off before
        the regulation changes, as the LBX driver does it."""
        hub.set_emission(prefix, False)
        hub.set_flag(prefix, Cmd.DIGITAL, Query.DIGITAL, False)
        hub.set_flag(prefix, Cmd.ANALOG, Query.ANALOG, False)
        hub.set_flag(prefix, Cmd.CURRENT_CONTROL, Query.CURRENT_CONTROL, self.current_control)
        hub.set_number(prefix, Cmd.CURRENT, Query.CURRENT_SETPOINT, self.current_percent)
        hub.set_flag(prefix, Cmd.DIGITAL, Query.DIGITAL, self.digital)
        hub.set_flag(prefix, Cmd.ANALOG, Query.ANALOG, self.analog)


# === the table ===


@dataclass(frozen=True)
class Table:
    calibration: PiecewiseLinearCalibration
    power_mw: tuple[float, float]
    """The power at each end of the table."""
    worst_percent: float
    """How far the table is from the reading at the current where it is furthest, in percent of that reading."""


def tabulate(points: Iterable[Point]) -> Table:
    """The table of the readings from the first current that lases to the last: see `LASING_MW` and `TOLERANCE`. Its
    powers keep 4 significant digits, and it is checked as the driver checks it."""
    measured = [(point.current_percent, point.power_mw) for point in points]
    first = next((i for i, (_, power) in enumerate(measured) if power >= LASING_MW), None)
    if first is None:
        raise ValueError(f"The laser never read {LASING_MW:g} mW: it did not lase")
    lasing = measured[first:]
    if len(lasing) < 2:
        raise ValueError(f"The laser lased only at {lasing[0][0]:g} %: measure more currents")
    for (_, before), (current, after) in pairwise(lasing):
        if after <= before:
            raise ValueError(f"The power does not rise at {current:g} %: check the laser, then measure again")
    knots = tuple((current, float(f"{power:.4g}")) for current, power in bench.knots(lasing, TOLERANCE))
    calibration = PiecewiseLinearCalibration(domain=(lasing[0][0], lasing[-1][0]), points=knots)
    ends = calibration_limits(calibration)
    worst = max(abs(calibration.forward(current) - power) / power for current, power in lasing)
    return Table(calibration, ends, worst * 100)


def fragment(calibration: PiecewiseLinearCalibration, indent: int = 0, note: str = "") -> str:
    """The table as YAML, to paste into the laser's init: ``indent`` spaces in, 6 points to a line, with ``note`` as
    a comment on its first line."""
    table = {"kind": calibration.kind, "domain": calibration.domain, "points": calibration.points}
    return bench.snippet("current_calibration", table, indent, note)


# === the command ===

app = cli.App(PROGRAM, package="vxl-drivers", title="Calibrate LBX", add_completion=False)


@app.command(
    epilog="""
        vxl-calibrate-lbx rig.yaml  # Every LBX laser in the rig, from 0 to 100 % of its current
        vxl-calibrate-lbx rig.yaml l405 l488 --to 30  # These 2, up to 30 %
    """
)
def calibrate_lbx(
    rig: Annotated[Path, typer.Argument(help="A rig file with Oxxius LBX lasers")],
    lasers: Annotated[
        list[str] | None, typer.Argument(help="LBX lasers in RIG: all of them when none is given")
    ] = None,
    to: Annotated[int, typer.Option(metavar="%", min=1, max=100, help="Last current: 100")] = 100,
    _version: cli.Version = False,
) -> None:
    """Measure Oxxius LBX lasers' own power reading against their current, as tables for their current_calibration.

    It asks whether the beam path is safe. Then each laser in turn emits continuously, in current control, while its
    current steps up from 0 to --to %. Its emission goes off after it, also on an error or Ctrl+C, and its settings go
    back as they were."""
    with cli.toolkit(logo=True) as ui:
        if not cli.interactive():
            raise cli.CommandError("Run it in a terminal", "It asks whether the beam path is safe")
        calibrate(ui, rig, lasers or [], Sweep(to_percent=to))


@dataclass(frozen=True)
class _Laser:
    """A laser of the run: its id in the rig file, and its reserved slot on its hub."""

    id: str
    hub: OxxiusHub
    slot: str
    model: str


def calibrate(ui: RichToolkit, rig: Path, laser_ids: list[str], sweep: Sweep) -> None:
    """Ask, open the hubs, then measure each laser in turn, and save its readings and table in a new folder by the
    rig file. A laser that fails stops the run: the ones before it are saved."""
    config = bench.read_rig(rig)
    entries = bench.devices_of(config, OxxiusLBXLaser)
    if unknown := [laser_id for laser_id in laser_ids if laser_id not in entries]:
        raise cli.CommandError(f"No LBX laser {unknown[0]!r} in {rig.name}", bench.has(rig, entries))
    inits = {laser_id: entries[laser_id].init for laser_id in laser_ids or entries}
    if not inits:
        raise cli.CommandError(f"No LBX laser in {rig.name}")
    for laser_id, init in inits.items():
        if "hub" not in init or "prefix" not in init:
            raise cli.CommandError(f"{laser_id}'s init needs its hub and prefix")
        if init["hub"] not in config.all_devices:
            raise cli.CommandError(f"{laser_id}'s hub {init['hub']!r} is not in {rig.name}")

    started = datetime.now(UTC)
    hub_ids = sorted({str(init["hub"]) for init in inits.values()})
    with bench.opened(ui, config, hub_ids) as devices:
        hubs = {hub_id: bench.device(devices, hub_id, OxxiusHub) for hub_id in hub_ids}
        try:
            lasers = [
                _reserve(hubs[str(init["hub"])], laser_id, str(init["prefix"])) for laser_id, init in inits.items()
            ]
            start = monotonic()
            lasers[0].hub.number(lasers[0].slot, Query.POWER)
            run = bench.Countdown(len(lasers) * sweep.steps, sweep.settle_s + sweep.samples * (monotonic() - start))
        except (ValueError, OxxiusError) as error:
            raise cli.CommandError(str(error), code=1) from None
        for laser in lasers:
            top = laser.hub.number(laser.slot, Query.MAX_POWER)
            ui.print(f"{laser.id}: {laser.slot}, {laser.model}, up to {top:g} mW", mark="info")
        names = " then ".join(laser.id for laser in lasers)
        span = f"0 to {sweep.to_percent} %"
        question = f"{names} will emit at {span}, for about {bench.about(run.left_s)}. Is the beam path safe?"
        if not cli.confirm(ui, question, False, "Turns them on, one at a time"):
            ui.print("Nothing measured. The lasers were not changed.", mark="info")
            return
        folder = bench.run_folder(rig, started)
        folder.mkdir(parents=True)
        for laser in lasers:
            points = _sweep(ui, laser, sweep, folder / f"{laser.id}.csv", run)
            _save(ui, rig, config, laser, points, folder, started)


def _reserve(hub: OxxiusHub, laser_id: str, prefix: str) -> _Laser:
    try:
        slot = hub.reserve(prefix, PROGRAM, family="LBX")
    except ValueError as error:
        raise ValueError(f"{laser_id}: {error}") from None
    return _Laser(laser_id, hub, slot, hub.query(slot, Query.MODEL))


def _sweep(ui: RichToolkit, laser: _Laser, sweep: Sweep, path: Path, run: bench.Countdown) -> tuple[Point, ...]:
    """Measure 1 laser, with a progress line for the whole run."""
    stop = f"Ctrl+C turns {laser.id} off"
    with (
        path.open("x", newline="", encoding="utf-8") as readings,
        ui.progress(laser.id, transient=True, bar=run, detail=stop) as line,
    ):

        def show(point: Point) -> None:
            run.count()
            line.log(f"{laser.id} {point.current_percent:g} %: {point.power_mw:.4g} mW")

        try:
            points = measure(laser.hub, laser.slot, sweep, readings, show)
        except (RuntimeError, OxxiusError) as error:
            raise cli.CommandError(f"{laser.id}: {error}", f"Its readings are in {cli.called(path)}", code=1) from None
    ui.print(f"Measured {laser.id} at {len(points)} currents, then turned it off", mark="done")
    return points


def _save(
    ui: RichToolkit, rig: Path, config: RigConfig, laser: _Laser, points: tuple[Point, ...], folder: Path, at: datetime
) -> None:
    """Show the laser's table, and save it by its readings."""
    readings = folder / f"{laser.id}.csv"
    try:
        made = tabulate(points)
    except ValueError as error:
        raise cli.CommandError(f"{laser.id}: {error}", f"Its readings are in {cli.called(readings)}") from None
    (lower, upper), (low, high) = made.calibration.domain, made.power_mw
    ui.print(
        f"{laser.id}: a table of {len(made.calibration.points)} points, {low:.4g} to {high:.4g} mW over {lower:g} to "
        f"{upper:g} %",
        mark="done",
        detail=f"It is within {made.worst_percent:.2g} % of the laser's reading at every current measured",
    )
    text = fragment(
        made.calibration, bench.init_column(rig, config, laser.id), f"the laser's reading, measured {at:%Y-%m-%d}"
    )
    cli.yaml(ui, text)
    path = folder / f"{laser.id}.yaml"
    path.write_text(
        f"# {laser.id}: {laser.slot}, {laser.model}, measured {at:%Y-%m-%d %H:%M} UTC\n{text}", encoding="utf-8"
    )
    ui.print(
        f"Saved {cli.called(path)}", mark="done", detail="Paste it into the laser's init, in place of its calibration"
    )


__all__ = [
    "COLUMNS",
    "LASING_MW",
    "TOLERANCE",
    "Point",
    "Sweep",
    "Table",
    "app",
    "fragment",
    "measure",
    "read_raw",
    "tabulate",
]
