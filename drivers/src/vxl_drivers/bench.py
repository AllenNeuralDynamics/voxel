"""What bench tools share: commands that a person runs with devices from a rig file, outside an instrument, such as
vxl-calibrate-lbx and vxl-calibrate-mpds. They run on `vxlib.cli`, which knows nothing about rig files.

- `read_rig`, `devices_of` and `one_of`: the devices of a rig file, as `vxl devices` reads a loose one, and the ones
  a command works with.
- `opened` and `device`: build some of them, with what they depend on, on this thread, and close them after.
- `Countdown`: how far a sweep has got, and when it ends, for the bar under a progress.
- `run_folder`, `init_column` and `snippet`: where a run saves its files, and its result as YAML to paste into an init.
- `knots`: as few measured points as a straight line between them allows, for a piecewise-linear calibration.
"""

from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

from pydantic import ValidationError
from rich_toolkit import RichToolkit
from rigup.build import dependencies
from rigup.device import Device
from vxlib.files import YamlDocument

from rigup import DeviceConfig, RigConfig, build_objects
from vxlib import cli

if TYPE_CHECKING:
    from vxlib.issues import Problem

# === the rig file ===


def read_rig(path: Path) -> RigConfig:
    """The devices of a rig file and of its nodes, as `vxl devices` reads a loose rig file."""
    if not path.is_file():
        raise cli.CommandError(f"No file {path}")
    try:
        data = YamlDocument.read(path).data or {}
    except ValueError as error:
        raise cli.CommandError(str(error)) from None
    if not isinstance(data, dict):
        raise cli.CommandError(f"{path.name} is not a rig file: it holds no devices")
    try:
        return RigConfig.model_validate({key: data[key] for key in ("devices", "nodes") if key in data})
    except ValidationError as error:
        first = error.errors()[0]
        raise cli.CommandError(f"{path.name}: {'.'.join(map(str, first['loc']))}: {first['msg']}") from None


def devices_of(config: RigConfig, kind: type) -> dict[str, DeviceConfig]:
    """The entries whose driver is a `kind`. An entry whose driver does not import is left out."""
    return {device_id: entry for device_id, entry in config.all_devices.items() if _is(entry, kind)}


def _is(entry: DeviceConfig, kind: type) -> bool:
    try:
        driver = entry.get_obj_class()
    except Exception:  # a vendor SDK can fail to import in any way
        return False
    return isinstance(driver, type) and issubclass(driver, kind)


def one_of(rig: Path, found: Mapping[str, DeviceConfig], wanted: str | None, what: str, flag: str) -> str:
    """The id of 1 of `found`, which are `what`: `wanted`, or the only one when it is None."""
    if wanted is None and len(found) == 1:
        return next(iter(found))
    if wanted is None:
        raise cli.CommandError(f"Give {flag}" if found else f"No {what} in {rig.name}", has(rig, found))
    if wanted not in found:
        raise cli.CommandError(f"No {what} {wanted!r} in {rig.name}", has(rig, found))
    return wanted


def has(rig: Path, found: Mapping[str, DeviceConfig]) -> str:
    return f"{rig.name} has {', '.join(found)}" if found else "An entry whose driver does not import is left out"


# === the devices ===


@contextmanager
def opened(ui: RichToolkit, config: RigConfig, device_ids: Sequence[str]) -> Generator[dict[str, Device]]:
    """The devices `device_ids`, and the ones they depend on, built in that order on this thread. They close
    afterwards, each before the ones it depends on."""
    entries = config.all_devices
    needed: dict[str, DeviceConfig] = {}
    for device_id in device_ids:
        needed |= {dependency: entries[dependency] for dependency in sorted(dependencies(entries, device_id))}
        needed[device_id] = entries[device_id]
    with ui.progress(f"Opening {', '.join(device_ids)}…", transient=True):
        built: Mapping[str, Device]
        problems: Mapping[str, Problem]
        built, problems = build_objects(needed, Device)
    try:
        if problems:
            device_id, problem = next(iter(problems.items()))
            raise cli.CommandError(f"Could not open {device_id}: {problem.msg}", code=1)
        yield dict(built)
    finally:
        for built_device in reversed(list(built.values())):
            built_device.dispose()


def device[D](devices: Mapping[str, Device], device_id: str, kind: type[D]) -> D:
    """An opened device, which must be a `kind`."""
    found = devices[device_id]
    if not isinstance(found, kind):
        raise cli.CommandError(f"{device_id} is a {type(found).__name__}: this needs a {kind.__name__}")
    return found


# === a sweep ===


class Countdown:
    """How far a sweep has got, and when it ends. Give it as the bar of a progress, ``ui.progress(title, bar=run)``,
    and `count` each step: the bar asks it each time it is drawn, so the time left runs down between steps.

    Each step takes `step_s` until 2 are done, then as long as the steps after the first took on average: the first
    comes after the setup, so it is not counted."""

    def __init__(self, steps: int, step_s: float) -> None:
        self.steps, self.step_s, self.done = steps, step_s, 0
        self._first_at = 0.0
        self._ends_at: float | None = None

    @property
    def left_s(self) -> float:
        """The whole sweep's estimate until the first step, then the time until the estimated end."""
        if self._ends_at is None:
            return self.steps * self.step_s
        return max(0.0, self._ends_at - monotonic())

    def count(self) -> None:
        now = monotonic()
        self.done += 1
        if self.done == 1:
            self._first_at = now
        else:
            self.step_s = (now - self._first_at) / (self.done - 1)
        self._ends_at = now + (self.steps - self.done) * self.step_s

    def __call__(self) -> tuple[float, str]:
        """How far the sweep is, and ``21/101, ends 17:42 (3 min)``."""
        left_s = self.left_s
        ends = datetime.now().astimezone() + timedelta(seconds=left_s)
        return self.done / self.steps, f"{self.done}/{self.steps}, ends {ends:%H:%M} ({about(left_s)})"


def about(seconds: float) -> str:
    """A time to the minute from 1.5 min, else to 5 s."""
    return f"{round(seconds / 60)} min" if seconds >= 90 else f"{max(5, 5 * round(seconds / 5))} s"


def knots(points: Sequence[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    """The first point, then each next one as far along as a straight line to it passes within `tolerance`, a
    fraction, of every point it skips, to the last."""
    kept = [points[0]]
    start = 0
    while start < len(points) - 1:
        end = start + 1
        while end + 1 < len(points) and _straight(points[start : end + 2], tolerance):
            end += 1
        kept.append(points[end])
        start = end
    return kept


def _straight(points: Sequence[tuple[float, float]], tolerance: float) -> bool:
    (x0, y0), (x1, y1) = points[0], points[-1]
    return all(abs(y0 + (y1 - y0) * (x - x0) / (x1 - x0) - y) <= tolerance * abs(y) for x, y in points[1:-1])


# === the result ===


def run_folder(rig: Path, started: datetime) -> Path:
    """A run's folder: in calibrations/, next to the rig file, named for when it started."""
    return rig.parent / "calibrations" / f"{started:%Y%m%dT%H%M%SZ}"


def init_column(rig: Path, config: RigConfig, device_id: str) -> int:
    """How far in the keys of a device's init sit in the rig file: 2 more than its init."""
    entry = YamlDocument.read(rig).editable()
    for key in config.component_location(device_id):
        entry = entry[key]
    return entry.lc.key("init")[1] + 2


def snippet(key: str, value: object, indent: int = 0, note: str = "") -> str:
    """``key: value`` as YAML to paste into an init, `indent` spaces in, with `note` as a comment on its first line.
    Mappings are blocks, a list of numbers is 1 line, and a list of pairs, such as a calibration's points, has 6 to a
    line."""
    lines = [f"{key}:" + (f"  # {note}" if note else ""), *_lines(value, "  ")]
    return "".join(" " * indent + line + "\n" for line in lines)


def _lines(value: object, pad: str) -> Generator[str]:
    if not isinstance(value, Mapping):
        raise TypeError(f"a snippet holds a mapping, not {value!r}")
    for key, item in value.items():
        if isinstance(item, Mapping):
            yield f"{pad}{key}:"
            yield from _lines(item, pad + "  ")
        elif isinstance(item, Sequence) and not isinstance(item, str) and item and _is_pair(item[0]):
            pairs = [f"[{_scalar(x)}, {_scalar(y)}]" for x, y in item]
            yield f"{pad}{key}: ["
            yield from (f"{pad}    {', '.join(pairs[i : i + 6])}," for i in range(0, len(pairs), 6))
            yield f"{pad}  ]"
        elif isinstance(item, Sequence) and not isinstance(item, str):
            yield f"{pad}{key}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f"{pad}{key}: {_scalar(item)}"


def _is_pair(item: object) -> bool:
    return isinstance(item, Sequence) and not isinstance(item, str) and len(item) == 2


def _scalar(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return cli.yaml_text(value, inline=True).strip()
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, int):
        return str(value)
    return cli.yaml_text(str(value), inline=True).strip()


__all__ = [
    "Countdown",
    "about",
    "device",
    "devices_of",
    "has",
    "init_column",
    "knots",
    "one_of",
    "opened",
    "read_rig",
    "run_folder",
    "snippet",
]
