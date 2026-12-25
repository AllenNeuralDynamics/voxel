"""Add a few tasks to instruments of the station, to build the Run page against.

Run from the repo root while those instruments are not open: ``uv run python scripts/seed_tasks.py [name ...]``. With no
names it seeds every instrument; ``--replace`` first removes the tasks it made before. An instrument that has other
tasks, that is not SPIM, or that does not open, is left as it is. The script skips Station startup and leaves ongoing
acquisitions alone."""

import argparse
import asyncio
import json
from contextlib import closing
from typing import TYPE_CHECKING, Any

from vxl_app.db.base import RECORDS
from vxl_app.settings import StationComputer, VoxelSettings
from vxl_app.station.acquisitions import StationAcquisitionRecorder
from vxl_app.station.db import StationDatabase
from vxl_app.station.logs import LogJournal
from vxl_app.station.station import AnyInstrument, Station
from vxl_spim.instrument import Microscope, SPIMView
from vxl_spim.task import SPIMTask
from vxlib.domain.machine import station_dir

from vxl.devices.camera.base import resolve_storage
from vxl.machine import Machine

if TYPE_CHECKING:
    from vxl.optics import SpecimenAxis

_DEPTH_UM = 100
# The tasks, in tiles of the active profile: a box about 2 by 3 tiles, a hull, 3 single points, and a small box with the
# first 2 profiles. They are moved to the middle of the specimen range, and shrunk when they would not fit in it.
_TASKS: list[tuple[str, str, list[tuple[float, float]], int]] = [
    ("block", "bounding_box", [(-0.9, -1.4), (0.9, 1.4)], 1),
    ("hull", "convex_hull", [(3, -1), (5.5, -0.5), (5, 1.5), (3.5, 1.2)], 1),
    ("spots", "explicit_points", [(-4, -1), (-4.5, 0.5), (-3.5, 1)], 1),
    ("pair", "bounding_box", [(-0.5, 3), (0.5, 4.5)], 2),
]
_FILL = 0.9


class Seeder:
    """Opens each named instrument of the station in turn and adds the tasks of ``_TASKS``."""

    def __init__(self, station: Station, *, replace: bool) -> None:
        self._station = station
        self._replace = replace

    @classmethod
    def main(cls) -> None:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("names", nargs="*", help="the instruments to seed; every one when left out")
        parser.add_argument("--replace", action="store_true", help="remove the tasks this script made before")
        args = parser.parse_args()
        settings = VoxelSettings.load()
        if not isinstance(settings, StationComputer):
            raise SystemExit("voxel.yaml runs no station.")
        machine = Machine(settings.machine)
        with closing(StationDatabase(station_dir(settings.id) / RECORDS)) as db:
            recorder = StationAcquisitionRecorder(
                db, LogJournal(db.logs), resolve_root=lambda spec: resolve_storage(machine, spec).target
            )
            seeder = cls(Station(settings, machine, db, recorder), replace=args.replace)
            asyncio.run(seeder.run(args.names))

    async def run(self, names: list[str]) -> None:
        for name in names or sorted(self._station.discover_instruments()):
            if self._replace:
                self._remove_seeded(name)
            try:
                await self._station.open_session(name)
            except Exception as error:
                print(f"{name}: does not open ({error})")
                continue
            session = self._station.session
            assert session is not None
            try:
                async with session.lend() as instrument:
                    print(f"{name}: {await self._seed(instrument)}")
            finally:
                await self._station.close_session(session.info.id)

    def _remove_seeded(self, name: str) -> None:
        """Drop this script's tasks from the saved state before the open, since a task outside the specimen range can
        keep the instrument from opening."""
        path = self._station.inspect(name).home / "state.json"
        if not path.exists():
            return
        state = json.loads(path.read_text())
        seeded = {task_id for task_id, *_ in _TASKS}
        state["plan"] = [task for task in state.get("plan", []) if task["id"] not in seeded]
        path.write_text(json.dumps(state, indent=2))

    async def _seed(self, instrument: AnyInstrument) -> str:
        if not isinstance(instrument, Microscope):
            return "not SPIM"
        view = instrument.view.value
        if not isinstance(view, SPIMView):
            return "not SPIM"
        if view.state.plan:
            return f"has {len(view.state.plan)} tasks already"
        if (tile := view.new_task_tile_um) is None:
            return "has no tile size"
        config = instrument.config
        a, b = config.scan.tiled()
        size = {axis: tile[axis][1] - tile[axis][0] for axis in (a, b)}
        stage = await instrument.stage_position()
        middle: dict[SpecimenAxis, float] = {}
        room: dict[SpecimenAxis, float] = {}
        for axis in (a, b, config.scan.axis):
            span = config.stage.axis(axis).specimen
            middle[axis] = span.middle if span else stage[axis]
            room[axis] = span.length if span else float("inf")
        laid = [point for _, _, points, _ in _TASKS for point in points]
        low = {a: min(p[0] for p in laid), b: min(p[1] for p in laid)}
        high = {a: max(p[0] for p in laid), b: max(p[1] for p in laid)}
        scale = min(1.0, *(_FILL * room[axis] / ((high[axis] - low[axis]) * size[axis]) for axis in (a, b)))
        profiles = list(view.state.profiles)
        start = middle[config.scan.axis]
        for task_id, kind, points, count in _TASKS:
            placed = [
                {
                    axis: round(middle[axis] + (value - (low[axis] + high[axis]) / 2) * size[axis] * scale, 1)
                    for axis, value in zip((a, b), point, strict=True)
                }
                for point in points
            ]
            data: dict[str, Any] = {
                "id": task_id,
                "region": {"outline": {"kind": kind, "points": placed}, "bounds": [start, start + _DEPTH_UM]},
                "profiles": profiles[:count],
            }
            await instrument.add_task(SPIMTask.complete(data, view.state.task))
        return f"added {', '.join(task_id for task_id, *_ in _TASKS)}"


if __name__ == "__main__":
    Seeder.main()
