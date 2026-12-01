"""Checks for `notes/design/planned-visits.md`, run on every rig of `rigs.py`: what the planner covers, what a visit
looks like on the map, and whether each candidate shape gives back the plan exactly, and at what size.

For each rig, 1 task: a box about 2.6 tiles wide on each tiled axis, around 0, with the rig's first 2 profiles.

- Coverage: points on a grid inside the task's region; a point is covered by a camera when some visit of a profile
  with that camera images it. Reported for each camera: the share of points never imaged, and the mean number of
  visits that image a point (1 is no overlap).
- Map: each visit's swept frame, seen along the map's 3rd axis (the prototype's rule: x and y for a z scan, else the
  scan axis and z). Reported: the corners of its shadow, and how much bigger its axis-aligned box is.
- Shapes: as the record's Visits; as defaults with overrides (each camera's frame per profile once, each stop's
  position, and a frame only where a stop differs); as the box shape (1 tile, the stops). Reported: the size as JSON,
  and whether the transforms come back exactly.

Run: ``PYTHONPATH=. uv run python -m prototypes.planned_visits.check``
"""

import asyncio
import json
import logging
import math
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from scipy.spatial import ConvexHull, QhullError
from vxl_instruments.spim.instrument import Microscope
from vxl_instruments.spim.plan import Planner, Volume
from vxl_instruments.spim.task import SPIMTask
from vxlib.vector import Transform, Vec3D

from vxl.instrument.config import Stage
from vxl.instrument.folder import InstrumentFolder
from vxl.records import Image, Records, Visit
from vxl.system import System

from .rigs import Rig

logging.disable(logging.WARNING)
AXES = ("z", "y", "x")
GRID = 25
DEPTH_POINTS = 9


@dataclass
class Result:
    """What the checks found on 1 rig."""

    rig: str
    failure: str = ""
    visits: int = 0
    stops: int = 0
    coverage: dict[str, tuple[float, float]] | None = None
    shadow: dict[str, tuple[int, float]] | None = None
    sizes: dict[str, int] | None = None
    overrides: int = 0
    exact: bool = False


class Check:
    """The checks on 1 open rig."""

    def __init__(self, rig: Rig, microscope: Microscope, sensors: dict[str, Any]) -> None:
        self.rig, self.m, self.sensors = rig, microscope, sensors
        self.config, self.state = microscope._config, microscope._store.value

    def task(self, kind: str = "bounding_box", iteration: str | None = None) -> SPIMTask:
        """A box about 2.6 tiles wide on each tiled axis, around 0; 300 µm deep on a z scan, 1500 µm long on others.
        ``kind`` makes it a triangle inside that box (``convex_hull``) or 3 points in it (``explicit_points``)."""
        profiles = list(self.state.profiles)[:2]
        scan, tiled = self.config.scan.axis, self.config.scan.tiled()
        middle = self.state.positions_at(dict.fromkeys(Stage.axes(), 0.0), {})
        tile = Planner(self.config, self.state, self.sensors).tile(profiles, middle)
        half = {ax: 1.3 * max(tile[ax].length, 50.0) for ax in tiled}
        a, b = tiled
        depth = 300.0 if scan == "z" else 1500.0
        corners = {
            "bounding_box": [{a: -half[a], b: -half[b]}, {a: half[a], b: half[b]}],
            "convex_hull": [{a: -half[a], b: -half[b]}, {a: half[a], b: -half[b]}, {a: 0.0, b: half[b]}],
            "explicit_points": [{a: -half[a], b: 0.0}, {a: 0.0, b: half[b]}, {a: half[a], b: -half[b]}],
        }[kind]
        region = {"outline": {"kind": kind, "points": corners}, "bounds": [0.0, depth]}
        fields: dict[str, Any] = {"id": "t", "region": region, "profiles": profiles}
        if iteration is not None:
            fields["iteration"] = iteration
        return SPIMTask.complete(fields, self.state.task)

    def coverage(self, task: SPIMTask, volumes: list[Volume]) -> dict[str, tuple[float, float]]:
        """For each camera (and profile): the share of the region's points that no visit images, and the mean count."""
        region, scan = task.region, self.config.scan.axis
        lines = {}
        for ax in AXES:
            extent = region.extent(ax)
            count = DEPTH_POINTS if ax == scan else GRID
            lines[ax] = np.linspace(extent.low + 1e-3, extent.high - 1e-3, count)
        zz, yy, xx = np.meshgrid(lines["z"], lines["y"], lines["x"], indexing="ij")
        points = np.stack([zz.ravel(), yy.ravel(), xx.ravel(), np.ones(zz.size)])
        found: dict[str, tuple[float, float]] = {}
        for profile in task.profiles:
            mine = [v for v in volumes if v.profile == profile]
            for camera in mine[0].transforms:
                counts = np.zeros(points.shape[1])
                for volume in mine:
                    counts += self.inside(volume.transforms[camera], points)
                found[f"{profile}/{camera}"] = (float(np.mean(counts == 0)), float(np.mean(counts)))
        return found

    @staticmethod
    def inside(transform: Transform, points: np.ndarray) -> np.ndarray:
        """Which points the transform's array holds, out to the outer edges of its first and last elements."""
        matrix = transform.matrix
        if abs(np.linalg.det(matrix[:3, :3])) < 1e-12:
            return np.zeros(points.shape[1])  # a flat array images no volume
        index = np.linalg.solve(matrix, points)[:3]
        shape = np.array(transform.shape, dtype=float)[:, None]
        return np.all((index >= -0.5) & (index <= shape - 0.5), axis=0).astype(float)

    def shadow(self, volumes: list[Volume]) -> dict[str, tuple[int, float]]:
        """For each camera: the corners of 1 visit's shadow on the map, and its axis-aligned box over its area."""
        scan = self.config.scan.axis
        view = ("x", "y") if scan == "z" else (scan, "z")
        found: dict[str, tuple[int, float]] = {}
        for camera, transform in volumes[0].transforms.items():
            corners = [
                transform.position(index.tolist())
                for index in np.array(np.meshgrid(*((-0.5, n - 0.5) for n in transform.shape))).T.reshape(-1, 3)
            ]
            flat = np.array([[getattr(c, view[0]), getattr(c, view[1])] for c in corners])
            box = np.ptp(flat[:, 0]) * np.ptp(flat[:, 1])
            try:
                hull = ConvexHull(flat)
                found[camera] = (len(hull.vertices), box / hull.volume)
            except QhullError:
                found[camera] = (2, math.inf)
        return found

    def shapes(self, task: SPIMTask, volumes: list[Volume]) -> tuple[dict[str, int], int, bool]:
        """The size of each shape as JSON, the overrides that defaults with overrides needs, and whether it gives back
        every transform exactly."""
        scan, tiled = self.config.scan.axis, self.config.scan.tiled()
        visits = [
            Visit(
                task=v.task,
                profile=v.profile,
                channels={
                    ch: {c: Image(transform=v.transforms[c]) for c in of}
                    for ch, of in self.state.profiles[v.profile].channels.items()
                },
            ).model_dump(mode="json")
            for v in volumes
        ]
        stops: list[tuple[float, ...]] = []
        for v in volumes:
            stop = tuple(getattr(v.start, ax) for ax in tiled)
            if stop not in stops:
                stops.append(stop)

        def frame(v: Volume, camera: str) -> dict[str, Any]:
            t = v.transforms[camera]
            origin = t.origin - Vec3D(**{ax: getattr(v.start, ax) for ax in AXES})
            return {
                "origin": [round(getattr(origin, ax), 6) for ax in AXES],
                "row": [round(getattr(t.steps[1], ax), 9) for ax in AXES],
                "column": [round(getattr(t.steps[2], ax), 9) for ax in AXES],
                "size": list(t.shape[1:]),
            }

        defaults = {}
        for v in volumes:
            if v.profile not in defaults:
                defaults[v.profile] = {
                    "frames": v.scan.count,
                    "spacing": abs(v.scan.spacing),
                    "cameras": {c: frame(v, c) for c in v.transforms},
                }
        overrides: dict[str, dict[str, Any]] = {}
        for v in volumes:
            stop = stops.index(tuple(getattr(v.start, ax) for ax in tiled))
            for c in v.transforms:
                if frame(v, c) != defaults[v.profile]["cameras"][c]:
                    overrides.setdefault(f"{stop}/{v.profile}", {})[c] = frame(v, c)
        low = min(v.scan.first for v in volumes if v.scan.spacing > 0)
        shape = {"profiles": defaults, "scan_low": low, "stops": [list(s) for s in stops], "overrides": overrides}

        alternate = task.path.scan.get(scan) == "alternate"
        order = (
            [(i, p) for i in range(len(stops)) for p in task.profiles]
            if task.iteration == "position_major"
            else [(i, p) for p in task.profiles for i in range(len(stops))]
        )
        exact = len(order) == len(volumes)
        for (i, p), v in zip(order, volumes, strict=False):
            spec = defaults[p]
            backward = alternate and i % 2 == 1
            first = low + spec["spacing"] * (spec["frames"] - 1) if backward else low
            start = {**dict(zip(tiled, stops[i], strict=True)), scan: first}
            for c, t in v.transforms.items():
                f = overrides.get(f"{i}/{p}", {}).get(c, spec["cameras"][c])
                origin = [f["origin"][k] + start[ax] for k, ax in enumerate(AXES)]
                step = [(-1 if backward else 1) * spec["spacing"] if ax == scan else 0.0 for ax in AXES]
                rebuilt = np.column_stack([step, f["row"], f["column"], origin])
                if not (
                    np.allclose(rebuilt, t.matrix[:3, :], atol=1e-5) and [spec["frames"], *f["size"]] == list(t.shape)
                ):
                    exact = False

        box = {"tile": [[0.0, 0.0], [0.0, 0.0]], "scan": [low, low], "stops": [list(s) for s in stops]}
        sizes = {"visits": len(json.dumps(visits)), "defaults": len(json.dumps(shape)), "box": len(json.dumps(box))}
        return sizes, sum(len(o) for o in overrides.values()), exact


class Main:
    """Runs every check on every rig, then prints the results."""

    @classmethod
    async def run(cls) -> None:
        results = [await cls.one(rig) for rig in Rig.all()]
        rigs = {rig.name: rig for rig in Rig.all()}
        for name in ("square", "oblique"):
            for kind, iteration in (
                ("convex_hull", None),
                ("explicit_points", None),
                ("bounding_box", "profile_major"),
            ):
                result = await cls.one(rigs[name], kind, iteration)
                result.rig = f"{name}, {kind}, {iteration or 'position_major'}"
                results.append(result)
        for r in results:
            if r.failure:
                print(f"{r.rig:10} PLANNER FAILED: {r.failure}")
                continue
            sizes = r.sizes or {}
            print(
                f"{r.rig:10}\n{'':10} {r.visits:3} visits, {r.stops:2} stops | sizes: visits {sizes['visits']} B, "
                f"defaults {sizes['defaults']} B ({r.overrides} overrides, exact: {r.exact}), box {sizes['box']} B"
            )
            for camera, (missed, mean) in (r.coverage or {}).items():
                print(f"{'':10}   {camera:16} never imaged {missed:6.1%}   mean visits per point {mean:4.2f}")
            for camera, (corners, ratio) in (r.shadow or {}).items():
                print(f"{'':10}   map shadow of {camera}: {corners} corners, box / shadow area {ratio:.2f}")

    @staticmethod
    async def one(rig: Rig, kind: str = "bounding_box", iteration: str | None = None) -> Result:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            folder = InstrumentFolder.create(rig.data(), "bench", tmp)
            records = Records(tmp / "r.sqlite3", resolve_root=lambda s: tmp / s.path.as_posix())
            system = System(store=tmp / "data", scratch=tmp / "s", remotes={}, max_ram_fraction=0.1)
            microscope = Microscope(folder, records=records, system=system)
            await microscope.open()
            try:
                sensors = {k: await h.sensor.get() for k, h in microscope._hal.area_cameras.items()}
                check = Check(rig, microscope, sensors)
                try:
                    task = check.task(kind, iteration)
                    state = check.state.model_copy(update={"plan": [task]})
                    plans = Planner(check.config, state, sensors).plan()
                except Exception as error:  # a planner failure is a finding
                    return Result(rig.name, failure=repr(error))
                if plans.fingerprint is None:
                    return Result(rig.name, failure=repr(plans.tasks[task.id]))
                volumes = list(plans.volumes)
                stops = len({tuple(getattr(v.start, ax) for ax in check.config.scan.tiled()) for v in volumes})
                sizes, overrides, exact = check.shapes(task, volumes)
                return Result(
                    rig.name,
                    visits=len(volumes),
                    stops=stops,
                    coverage=check.coverage(task, volumes),
                    shadow=check.shadow(volumes),
                    sizes=sizes,
                    overrides=overrides,
                    exact=exact,
                )
            finally:
                await microscope.close()


if __name__ == "__main__":
    asyncio.run(Main.run())
