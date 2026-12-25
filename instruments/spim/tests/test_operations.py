"""Every operation that the SPIM microscope declares itself, run once through ``execute`` on simulated devices."""

import asyncio
import http.client
import json
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from ome_zarr_writer import ScaleLevel
from vxl_app.api.instrument import get_instrument
from vxl_app.api.instrument import router as instrument_routes
from vxl_app.api.transport import Listener
from vxl_app.station.db import StationDatabase
from vxl_spim.instrument import Microscope
from vxl_spim.task import SPIMTask
from vxlib.domain.machine import MachineSettings
from vxlib.domain.metadata import Operator

from vxl.instrument.folder import InstrumentFolder
from vxl.machine import Machine

from .support import make_recorder, simulated, template

_REGION = {"outline": {"kind": "explicit_points", "points": [{"x": 0, "y": 0}]}, "bounds": [0, 1]}


def _task(microscope: Microscope, task_id: str) -> Mapping[str, Any]:
    task = SPIMTask.complete({"id": task_id, "region": _REGION, "profiles": ["gfp"]}, microscope.view.value.state.task)
    return {"task": task.model_dump(mode="json")}


_EXAMPLES: dict[str, Mapping[str, Any] | Callable[[Microscope], Mapping[str, Any]]] = {
    "add_task": lambda m: _task(m, "a"),
    "preview_plan": {"task_id": "a", "region": {**_REGION, "bounds": [0, 5]}},
    "update_task": {"task_id": "a", "overlap": {"x": "20 %", "y": "10 %"}},
    "update_task_metadata": {"task_id": "a", "fields": {"notes": "left hemisphere"}},
    "reorder_tasks": {"task_ids": ["b", "a"]},
    "remove_tasks": {"task_ids": ["b"]},
    "rename_task": {"task_id": "a", "new_id": "c"},
    "update_profile": {"profile_id": "gfp", "spacing": 2.5, "label": "GFP"},
    "update_writer_settings": {"shard_frame_chunks": 4},
    "set_preview_channels": {"channels": ["camera"]},
    "set_camera_region": {"camera": "camera", "region": None},
    "start_preview": {},
    "stop_preview": {},
    "start_acquisition": {"operator": {"id": "computer:ana", "name": "ana"}, "name": "beads"},
    "stop_acquisition": {},
}
"""1 valid call of each operation that the SPIM microscope declares itself, in the order they run; a function
builds arguments that need the instrument."""


@pytest.fixture
async def opened(config_data: dict[str, Any], tmp_path: Path) -> AsyncIterator[Microscope]:
    """An open microscope on simulated devices."""
    folder = InstrumentFolder.create(template(simulated(config_data)), "left", tmp_path)
    recorder = make_recorder(tmp_path / "records.sqlite3", tmp_path)
    machine = Machine(MachineSettings(store=tmp_path / "data", scratch=tmp_path / "scratch", max_ram_fraction=0.1))
    microscope = Microscope(folder, recorder=recorder, machine=machine)
    await microscope.open()
    await microscope.update_writer_settings(max_level=ScaleLevel.L2, batch_frames=4)  # fits the test's RAM share
    yield microscope
    await microscope.close()


def test_every_operation_the_microscope_declares_has_an_example() -> None:
    assert {name for name in Microscope.operations if name in vars(Microscope)} == set(_EXAMPLES)


async def test_every_operation_runs_and_each_state_change_is_1_undo_step(opened: Microscope) -> None:
    for name, example in _EXAMPLES.items():
        if name == "reorder_tasks":
            await opened.execute("add_task", _task(opened, "b"))
        args = example(opened) if callable(example) else example
        before = opened.view.value.state
        await opened.execute(name, args)
        if opened.operations[name].intent in ("create", "update", "delete") or name in (
            "reorder_tasks",
            "remove_tasks",
            "rename_task",
        ):
            assert opened.view.value.state != before, name
            await opened.execute("undo", {})
            assert opened.view.value.state == before, f"{name} is more than 1 undo step"
            await opened.execute("redo", {})


async def test_the_routes_fill_the_operator_from_the_request_never_from_the_body(
    opened: Microscope, tmp_path: Path
) -> None:
    await opened.execute("add_task", _task(opened, "a"))
    app = FastAPI()
    app.include_router(instrument_routes, prefix="/instrument")
    app.dependency_overrides[get_instrument] = lambda: opened
    async with Listener(app) as listener:
        described = await asyncio.to_thread(_answer, listener.port, "GET", "/instrument/interface", None, {})
        body = {"name": "beads", "operator": {"id": "lab:someone", "name": "Someone"}}
        headers = {"Vxl-Operator": "computer:jane", "Vxl-Operator-Name": "Jane%20Doe"}
        started = await asyncio.to_thread(
            _answer, listener.port, "POST", "/instrument/commands/start_acquisition", body, headers
        )
    await opened.stop_acquisition()

    assert "operator" not in described["operations"]["start_acquisition"]["params"]["properties"]
    with closing(StationDatabase(tmp_path / "records.sqlite3")) as db:
        record = await db.read(db.acquisitions.get, UUID(started))
    assert record.operator == Operator(id="computer:jane", name="Jane Doe")


def _answer(port: int, method: str, path: str, body: object, headers: dict[str, str]) -> Any:
    """The JSON answer of 1 request to the routes on ``port``."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        written = None if body is None else json.dumps(body).encode()
        connection.request(method, path, written, {"Content-Type": "application/json", **headers})
        answer = connection.getresponse()
        assert answer.status == 200, answer.read()
        return json.loads(answer.read())
    finally:
        connection.close()
