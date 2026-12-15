"""vxl-calibrate-mpds: find an MPDS line's best RF frequency and measure its light against its RF power, as the
``settings`` of its modulator.

    vxl-calibrate-mpds rig.yaml aotf561 --laser l561 --power 300  # 5 MHz each side of the line's frequency
    vxl-calibrate-mpds rig.yaml --power 300 --mhz 95 105 0.5 --plot  # the rig's only line and laser

Each run saves <id>.csv, the readings, and <id>.yaml, the settings to paste into the line's init, in
calibrations/<time>/ next to the rig file; ``--plot`` adds <id>.png."""

import csv
import webbrowser
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from functools import partial
from itertools import pairwise
from math import isclose, isfinite
from pathlib import Path
from statistics import mean
from time import monotonic, sleep
from typing import Annotated, Any, Literal, Self, TextIO

import typer
from pydantic import Field, FiniteFloat, ValidationError, model_validator
from rich_toolkit import RichToolkit
from vxl_core.devices.light import Laser, PowerMeter
from vxlib.calibration import CalibrationModel, PiecewiseLinearCalibration, PolynomialCalibration
from vxlib.schema import FrozenModel

from rigup import RigConfig
from vxl_drivers import bench
from vxl_drivers.modulators.mpds.hub import InputMode, MPDSHub
from vxl_drivers.modulators.mpds.modulator import MPDSModulator
from vxl_drivers.modulators.mpds.settings import MPDSCalibration, MPDSSettings
from vxlib import cli

TOLERANCE = 0.002
"""A piecewise-linear table's lines pass within 0.2 % of every point of the branch it keeps."""


# === measuring ===


class SweepConfig(FrozenModel):
    """Bounded search grid, source reference, and measurement timing."""

    line: int = Field(ge=1)
    source_power_mw: FiniteFloat = Field(gt=0)
    min_frequency_mhz: FiniteFloat = Field(gt=0)
    max_frequency_mhz: FiniteFloat = Field(gt=0)
    frequency_step_mhz: FiniteFloat = Field(gt=0)
    min_rf_power_dbm: FiniteFloat = Field(ge=0)
    max_rf_power_dbm: FiniteFloat = Field(ge=0)
    rf_power_step_dbm: FiniteFloat = Field(gt=0)
    settle_s: FiniteFloat = Field(default=0.5, ge=0)
    samples_per_point: int = Field(default=3, ge=1)
    sample_interval_s: FiniteFloat = Field(default=0.05, ge=0)

    @model_validator(mode="after")
    def _validate_grid(self) -> Self:
        if len(self.powers) < 2:
            raise ValueError("Power sweep requires at least two RF settings")
        _ = self.frequencies
        return self

    @property
    def frequencies(self) -> list[float]:
        return grid(self.min_frequency_mhz, self.max_frequency_mhz, self.frequency_step_mhz, 3)

    @property
    def powers(self) -> list[float]:
        return grid(self.min_rf_power_dbm, self.max_rf_power_dbm, self.rf_power_step_dbm, 1)

    @property
    def steps(self) -> int:
        """The measurements of a run: every frequency at every power, then every power again at the best frequency."""
        return (len(self.frequencies) + 1) * len(self.powers)


def grid(lower: float, upper: float, step: float, digits: int) -> list[float]:
    """Inclusive grid with exact hardware-resolution endpoints and no hidden rounding."""
    if upper < lower or step <= 0:
        raise ValueError("Sweep limits must be ordered and step positive.")
    for value in (lower, upper, step):
        if not isfinite(value) or not isclose(value, round(value, digits), rel_tol=0, abs_tol=1e-9):
            raise ValueError(f"Sweep values must use {10**-digits:g} increments.")
    count = (upper - lower) / step
    if not isclose(count, round(count), rel_tol=0, abs_tol=1e-7):
        raise ValueError("Sweep step must divide the interval exactly.")
    if count > 100000:
        raise ValueError("Sweep axis exceeds 100000 intervals.")
    return [round(lower + i * step, digits) for i in range(round(count) + 1)]


class Measurement(FrozenModel):
    """Mean optical power at one RF command; individual readings remain in CSV."""

    frequency_mhz: float
    rf_power_dbm: float
    power_mw: float


class SweepResult(FrozenModel):
    search: tuple[Measurement, ...]
    response: tuple[Measurement, ...]
    wavelength_nm: float
    source_reference_mw: float


def collect(
    source: Laser,
    mpds: MPDSHub,
    meter: PowerMeter,
    config: SweepConfig,
    output: TextIO,
    progress: Callable[[str, Measurement], None] = lambda *_: None,
) -> SweepResult:
    """Search the frequency and RF power grid, then measure the power response at the frequency of the
    strongest reading. Flush each raw sample to CSV, and give each measurement to ``progress`` with its phase.
    During sweep cleanup, attempt both RF inhibition and source shutdown."""
    frequencies, powers = config.frequencies, config.powers
    for frequency in frequencies:
        mpds.validate_frequency(frequency)
    for power in powers:
        mpds.validate_power(power)
    writer = csv.writer(output)
    writer.writerow(("phase", "frequency_mhz", "rf_power_dbm", "sample", "power_mw"))
    output.flush()
    with ExitStack() as cleanup:
        cleanup.callback(source.off)
        cleanup.callback(mpds.inhibit_line, config.line)
        mpds.inhibit_line(config.line)
        source.off()
        source.set_control_mode("software")
        if source.control_mode != "software":
            raise RuntimeError("Source did not establish software control.")
        source.set_power(config.source_power_mw)
        reference = float(source.power)
        if not isclose(reference, config.source_power_mw, rel_tol=0, abs_tol=1e-6):
            raise ValueError("Source cannot represent the requested calibration reference.")
        wavelength = float(source.wavelength)
        meter.wavelength = wavelength
        if not isclose(float(meter.wavelength), wavelength, rel_tol=0, abs_tol=1e-6):
            raise ValueError("Meter cannot represent the source wavelength.")
        mpds.set_input_mode(config.line, InputMode.INTERNAL)
        source.on()
        if not source.is_on:
            raise RuntimeError("Source did not enable.")

        measure = partial(_measure, source, mpds, meter, config, output)

        search = []
        for power in powers:
            for frequency in frequencies:
                search.append(measure("search", frequency, power))
                progress("search", search[-1])
        best = max(search, key=lambda point: point.power_mw)
        response = []
        for power in powers:
            response.append(measure("response", best.frequency_mhz, power))
            progress("response", response[-1])
        return SweepResult(
            search=tuple(search), response=tuple(response), wavelength_nm=wavelength, source_reference_mw=reference
        )


def _measure(
    source: Laser,
    mpds: MPDSHub,
    meter: PowerMeter,
    config: SweepConfig,
    output: TextIO,
    phase: str,
    frequency: float,
    power: float,
) -> Measurement:
    mpds.set_enabled(config.line, False)
    mpds.set_frequency(config.line, frequency)
    mpds.set_power(config.line, power)
    mpds.set_enabled(config.line, True)
    sleep(config.settle_s)
    writer = csv.writer(output)
    readings = []
    for sample in range(config.samples_per_point):
        if sample:
            sleep(config.sample_interval_s)
        if not source.is_on:
            raise RuntimeError("Source enable was lost during calibration.")
        reading = meter.power
        if reading is None or not isfinite(reading):
            raise ValueError("Meter returned no valid reading.")
        readings.append(reading)
        writer.writerow((phase, frequency, power, sample, reading))
        output.flush()
    return Measurement(frequency_mhz=frequency, rf_power_dbm=power, power_mw=mean(readings))


# === the fit ===


def fit_settings(
    result: SweepResult,
    *,
    kind: Literal["piecewise_linear", "polynomial"] = "piecewise_linear",
    degree: int = 3,
) -> MPDSSettings:
    """Use the measured peak as 100% optical output. Of the monotonic branches that reach the peak,
    fit the one extending to the lowest measured optical power. The branch endpoints bound the RF domain.
    A piecewise-linear table keeps the points that `TOLERANCE` needs, the endpoints always."""
    response = result.response
    peak = max(range(len(response)), key=lambda index: response[index].power_mw)
    full_scale = response[peak].power_mw
    if full_scale <= 0:
        raise ValueError("No positive optical response measured.")
    left = right = peak
    while left > 0 and 0 <= response[left - 1].power_mw < response[left].power_mw:
        left -= 1
    while right + 1 < len(response) and 0 <= response[right + 1].power_mw < response[right].power_mw:
        right += 1
    branches = [response[left : peak + 1], response[peak : right + 1]]
    usable = [branch for branch in branches if len(branch) >= 2]
    if not usable:
        raise ValueError("No monotonic branch reaches the maximum; inspect CSV and adjust sampling.")
    branch = min(usable, key=lambda values: min(point.power_mw for point in values))
    points = tuple((point.rf_power_dbm, point.power_mw / full_scale * 100) for point in branch)
    domain = (points[0][0], points[-1][0])
    mapping: CalibrationModel
    if kind == "piecewise_linear":
        mapping = PiecewiseLinearCalibration(domain=domain, points=tuple(bench.knots(points, TOLERANCE)))
    else:
        fitted = PolynomialCalibration.fit(points, degree=degree)
        endpoint_maximum = max(fitted.forward(domain[0]), fitted.forward(domain[1]))
        if endpoint_maximum <= 0:
            raise ValueError("Polynomial fit has no positive full-scale response.")
        mapping = PolynomialCalibration(
            domain=domain, coefficients=tuple(value * 100 / endpoint_maximum for value in fitted.coefficients)
        )
    return MPDSSettings(
        frequency_mhz=response[peak].frequency_mhz,
        min_rf_power_dbm=domain[0],
        max_rf_power_dbm=domain[1],
        calibration=MPDSCalibration(
            wavelength_nm=result.wavelength_nm,
            source_reference_mw=result.source_reference_mw,
            measured_full_scale_mw=full_scale,
            mapping=mapping,
        ),
    )


def save_plot(result: SweepResult, settings: MPDSSettings, path: Path) -> None:
    """Save sweep heatmap and selected-frequency fit in one figure without opening a GUI."""
    import numpy as np  # noqa: PLC0415
    from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: PLC0415
    from matplotlib.figure import Figure  # noqa: PLC0415

    frequencies = sorted({point.frequency_mhz for point in result.search})
    powers = sorted({point.rf_power_dbm for point in result.search})
    readings = {(point.frequency_mhz, point.rf_power_dbm): point.power_mw for point in result.search}
    data = [[readings[(frequency, power)] for frequency in frequencies] for power in powers]
    figure = Figure(figsize=(12, 5), layout="constrained")
    FigureCanvasAgg(figure)
    sweep_ax, response_ax = figure.subplots(1, 2)

    def edges(values: list[float], resolution: float) -> list[float]:
        if len(values) == 1:
            return [values[0] - resolution / 2, values[0] + resolution / 2]
        return [
            values[0] - (values[1] - values[0]) / 2,
            *((left + right) / 2 for left, right in pairwise(values)),
            values[-1] + (values[-1] - values[-2]) / 2,
        ]

    heatmap = sweep_ax.pcolormesh(edges(frequencies, 0.001), edges(powers, 0.1), data, shading="flat", cmap="viridis")
    figure.colorbar(heatmap, ax=sweep_ax, label="Measured power (mW)")
    best = max(result.search, key=lambda point: point.power_mw)
    sweep_ax.plot(best.frequency_mhz, best.rf_power_dbm, "r*", markersize=14, label="Measured maximum")
    sweep_ax.set(xlabel="RF frequency (MHz)", ylabel="RF power (dBm)", title="Frequency / power search")
    sweep_ax.legend()
    calibration = settings.calibration
    if calibration is None:
        raise ValueError("Plot requires calibrated settings.")
    x = np.linspace(settings.min_rf_power_dbm, settings.max_rf_power_dbm, 300)
    y = [calibration.mapping.forward(float(value)) / 100 * calibration.measured_full_scale_mw for value in x]
    response_ax.scatter(
        [point.rf_power_dbm for point in result.response],
        [point.power_mw for point in result.response],
        label="Measured means",
    )
    response_ax.plot(x, y, label=calibration.mapping.kind)
    response_ax.axvspan(
        settings.min_rf_power_dbm, settings.max_rf_power_dbm, alpha=0.1, color="green", label="Operating interval"
    )
    response_ax.set(
        xlabel="RF power (dBm)", ylabel="Optical power (mW)", title=f"Response at {settings.frequency_mhz:g} MHz"
    )
    response_ax.legend()
    figure.suptitle(f"{result.wavelength_nm:g} nm | Source reference {result.source_reference_mw:g} mW")
    figure.savefig(path, dpi=160)


# === the command ===

PROGRAM = "vxl-calibrate-mpds"

app = cli.App(PROGRAM, package="vxl-drivers", title="Calibrate MPDS", add_completion=False)

type Grid = tuple[float, float, float]


@app.command(
    epilog="""
        vxl-calibrate-mpds rig.yaml aotf561 --laser l561 --power 300  # 5 MHz each side of its frequency
        vxl-calibrate-mpds rig.yaml --power 300 --mhz 95 105 0.5 --dbm 5 20 0.5 --plot  # Its only line and laser
    """
)
def calibrate_mpds(
    rig: Annotated[Path, typer.Argument(help="A rig file with an MPDS line as a modulator")],
    power: Annotated[float, typer.Option(metavar="MW", help="The laser's power while it emits")],
    modulator: Annotated[str | None, typer.Argument(help="The line: needed when RIG has several")] = None,
    laser: Annotated[
        str | None, typer.Option(metavar="ID", help="The laser that feeds the line: needed when RIG has several")
    ] = None,
    meter: Annotated[
        str | None, typer.Option(metavar="ID", help="The power meter: needed when RIG has several")
    ] = None,
    mhz: Annotated[
        tuple[float, float, float] | None,
        typer.Option(metavar="FROM TO STEP", help="Frequencies: 5 MHz each side of the line's, by 1"),
    ] = None,
    dbm: Annotated[
        tuple[float, float, float] | None,
        typer.Option(metavar="FROM TO STEP", help="RF powers: the MPDS's whole range, by 1"),
    ] = None,
    plot: Annotated[bool, typer.Option("--plot", help="Save and open a plot of the search and the response")] = False,
    _version: cli.Version = False,
) -> None:
    """Find an MPDS line's best RF frequency, and measure its light against its RF power, as its settings.

    It asks whether the beam path is safe. Then the laser emits at --power while the line searches every frequency at
    every RF power, then measures the RF powers again at the best frequency. The line and the laser go off after, also
    on an error or Ctrl+C, and the laser stays in software control."""
    with cli.toolkit(logo=True) as ui:
        if not cli.interactive():
            raise cli.CommandError("Run it in a terminal", "It asks whether the beam path is safe")
        if plot:
            _can_plot()
        calibrate(ui, rig, modulator, laser, meter, power, mhz, dbm, plot=plot)


def _can_plot() -> None:
    """Fail before any hardware opens when matplotlib is missing."""
    try:
        from matplotlib.figure import Figure  # noqa: PLC0415
    except ImportError:
        raise cli.CommandError("--plot needs matplotlib", "Install vxl-drivers[mpds-calibration]") from None
    _ = Figure


def calibrate(
    ui: RichToolkit,
    rig: Path,
    modulator: str | None,
    laser: str | None,
    meter: str | None,
    power: float,
    mhz: Grid | None,
    dbm: Grid | None,
    *,
    plot: bool = False,
) -> None:
    """Ask, open the devices, measure, then save the readings and the settings in a new folder by the rig file."""
    config = bench.read_rig(rig)
    line_id = bench.one_of(rig, bench.devices_of(config, MPDSModulator), modulator, "MPDS line", "MODULATOR")
    laser_id = bench.one_of(rig, bench.devices_of(config, Laser), laser, "laser", "--laser")
    meter_id = bench.one_of(rig, bench.devices_of(config, PowerMeter), meter, "power meter", "--meter")
    init = config.all_devices[line_id].init
    if "hub" not in init or "line" not in init or "settings" not in init:
        raise cli.CommandError(f"{line_id}'s init needs its hub, line and settings")
    hub_id = str(init["hub"])
    try:
        settings = MPDSSettings.model_validate(init["settings"])
    except ValidationError as error:
        raise cli.CommandError(f"{line_id}'s settings: {cli.message(error)}") from None

    started = datetime.now(UTC)
    with bench.opened(ui, config, [hub_id, laser_id, meter_id]) as devices:
        hub = bench.device(devices, hub_id, MPDSHub)
        source = bench.device(devices, laser_id, Laser)
        light = bench.device(devices, meter_id, PowerMeter)
        sweep = _sweep(hub, int(init["line"]), settings, power, mhz, dbm)
        try:
            hub.reserve_line(sweep.line, PROGRAM)
        except ValueError as error:
            raise cli.CommandError(f"{line_id}: {error}", code=1) from None
        start = monotonic()
        _ = light.power
        step_s = sweep.settle_s + sweep.samples_per_point * (monotonic() - start + sweep.sample_interval_s)
        run = bench.Countdown(sweep.steps, step_s)
        ui.print(f"{line_id}: line {sweep.line} of {hub_id}", mark="info", detail=_grid(sweep))
        question = (
            f"{laser_id} will emit at {power:g} mW into {line_id} for about {bench.about(run.left_s)}, while "
            f"{meter_id} reads the light. Is the beam path safe?"
        )
        if not cli.confirm(ui, question, False, f"Turns {laser_id} on"):
            ui.print(f"Nothing measured. {laser_id} was not turned on.", mark="info")
            return
        folder = bench.run_folder(rig, started)
        folder.mkdir(parents=True)
        result = _collect(ui, line_id, laser_id, (source, hub, light), sweep, folder / f"{line_id}.csv", run)
    _save(ui, rig, config, line_id, laser_id, result, folder, started, plot=plot)


def _sweep(
    hub: MPDSHub, line: int, settings: MPDSSettings, power: float, mhz: Grid | None, dbm: Grid | None
) -> SweepConfig:
    """The grid to measure: as asked, or 5 MHz each side of the line's frequency within the MPDS's range, and every
    RF power the MPDS allows, by 1 each."""
    centre = settings.frequency_mhz
    mhz = mhz or (max(hub.min_frequency_mhz, round(centre - 5, 3)), min(hub.max_frequency_mhz, round(centre + 5, 3)), 1)
    dbm = dbm or (hub.min_power_dbm, hub.max_power_dbm, 1)
    try:
        return SweepConfig(
            line=line,
            source_power_mw=power,
            min_frequency_mhz=mhz[0],
            max_frequency_mhz=mhz[1],
            frequency_step_mhz=mhz[2],
            min_rf_power_dbm=dbm[0],
            max_rf_power_dbm=dbm[1],
            rf_power_step_dbm=dbm[2],
        )
    except ValidationError as error:
        raise cli.CommandError(cli.message(error), "Give --power, --mhz and --dbm on the MPDS's grid") from None


def _grid(sweep: SweepConfig) -> str:
    mhz, dbm = sweep.frequencies, sweep.powers
    return f"{mhz[0]:g} to {mhz[-1]:g} MHz in {len(mhz)} steps, at {dbm[0]:g} to {dbm[-1]:g} dBm in {len(dbm)} steps"


def _collect(
    ui: RichToolkit,
    line_id: str,
    laser_id: str,
    devices: tuple[Laser, MPDSHub, PowerMeter],
    sweep: SweepConfig,
    path: Path,
    run: bench.Countdown,
) -> SweepResult:
    """Measure, with a progress line."""
    stop = f"Ctrl+C turns {laser_id} off"
    source, hub, light = devices
    with (
        path.open("x", newline="", encoding="utf-8") as readings,
        ui.progress(line_id, transient=True, bar=run, detail=stop) as line,
    ):

        def show(_phase: str, point: Measurement) -> None:
            run.count()
            line.log(f"{line_id} {point.frequency_mhz:g} MHz, {point.rf_power_dbm:g} dBm: {point.power_mw:.4g} mW")

        try:
            result = collect(source, hub, light, sweep, readings, show)
        except (RuntimeError, ValueError, ConnectionError) as error:
            raise cli.CommandError(f"{line_id}: {error}", f"Its readings are in {cli.called(path)}", code=1) from None
    ui.print(f"Measured {line_id} at {run.done} settings, then turned {laser_id} off", mark="done")
    return result


def _save(
    ui: RichToolkit,
    rig: Path,
    config: RigConfig,
    line_id: str,
    laser_id: str,
    result: SweepResult,
    folder: Path,
    at: datetime,
    *,
    plot: bool,
) -> None:
    """Show the line's settings, and save them by its readings."""
    readings = folder / f"{line_id}.csv"
    try:
        settings = fit_settings(result)
    except ValueError as error:
        raise cli.CommandError(f"{line_id}: {error}", f"Its readings are in {cli.called(readings)}") from None
    best = max(result.search, key=lambda point: point.power_mw)
    ui.print(
        f"{line_id}: most light at {best.frequency_mhz:g} MHz and {best.rf_power_dbm:g} dBm, {best.power_mw:.4g} mW",
        mark="done",
        detail=f"Settings from {settings.minimum_level_percent:.3g} to 100 % of it, over "
        f"{settings.min_rf_power_dbm:g} to {settings.max_rf_power_dbm:g} dBm",
    )
    note = f"with {laser_id} at {result.source_reference_mw:g} mW, measured {at:%Y-%m-%d}"
    text = bench.snippet("settings", _plain(settings), bench.init_column(rig, config, line_id), note)
    cli.yaml(ui, text)
    path = folder / f"{line_id}.yaml"
    path.write_text(f"# {line_id}: measured {at:%Y-%m-%d %H:%M} UTC\n{text}", encoding="utf-8")
    ui.print(f"Saved {cli.called(path)}", mark="done", detail="Paste it into the line's init, in place of its settings")
    if plot:
        _plot(ui, result, settings, folder / f"{line_id}.png")


def _plain(settings: MPDSSettings) -> dict[str, Any]:
    """The settings as an init takes them: the calibration's kind first, and only the values it does not default."""
    data = settings.model_dump(mode="json")
    if settings.calibration is not None:
        mapping = settings.calibration.mapping
        data["calibration"]["mapping"] = {
            "kind": mapping.kind,
            **mapping.model_dump(mode="json", exclude_defaults=True),
        }
    return data


def _plot(ui: RichToolkit, result: SweepResult, settings: MPDSSettings, path: Path) -> None:
    save_plot(result, settings, path)
    try:
        opened = webbrowser.open(path.resolve().as_uri())
    except Exception:  # a session without a viewer fails in several ways
        opened = False
    ui.print(f"Saved {cli.called(path)}", mark="done", detail="" if opened else "Open it to see the plot")


__all__ = ["PROGRAM", "app", "calibrate"]
