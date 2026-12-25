"""Tests for the station service: its HTTP operations and its feed, over real sockets on a local port."""

import asyncio
import datetime as dt
import errno
import json
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, aclosing
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from vxl_app.api.instrument import get_instrument
from vxl_app.api.instrument import router as instrument_routes
from vxl_app.api.problems import answer_failures
from vxl_app.api.transport import Listener
from vxl_app.db.replication import PageRequest
from vxl_app.hub.db import hub_database
from vxl_app.server.app import create_app
from vxl_app.settings import HubSettings, StationComputer, StationSettings
from vxl_app.station.db import RECORDS_SCHEMA, STATION_RECORD_TABLES
from vxl_app.station.service import StationService
from vxl_app.station.station import AnyInstrument
from vxlib.domain.machine import MachineSettings
from vxlib.domain.metadata import MetadataSchemaChoice, Operator
from vxlib.imaging import Transform
from vxlib.sqlite import DatabaseReader
from vxlib.vector import Vec3D

from vxl.acquisition import Acquisition, Image, Visit

from .support import TEMPLATE, call, state_messages

SCOPE = StationComputer(
    machine=MachineSettings(id="a123456789abcdefghjkmnpqrs"), station=StationSettings(name="scope", hub=HubSettings())
)

_TRANSFORM = Transform(
    Vec3D(z=0.0, y=0.0, x=0.0),
    (Vec3D(z=1.0, y=0.0, x=0.0), Vec3D(z=0.0, y=1.0, x=0.0), Vec3D(z=0.0, y=0.0, x=1.0)),
    (2, 4, 4),
)


@pytest.fixture
async def service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AsyncIterator[StationService]:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path / ".voxel"))
    async with StationService(SCOPE, port=0) as running:
        await running.station.create_instrument("bench", TEMPLATE)
        yield running


def _lend(service: StationService) -> AbstractAsyncContextManager[AnyInstrument]:
    """The instrument of the open session, for 1 operation."""
    session = service.station.session
    assert session is not None
    return session.lend()


def _app(service: StationService) -> FastAPI:
    """The server of the station of ``service``, which runs the hub of ``voxel.yaml``."""
    return create_app(SCOPE, hub=hub_database(SCOPE), stations=service.db.path.parent.parent, station=service.url)


@pytest.mark.slow
async def test_the_metadata_types_of_the_station_are_listed_by_its_server(service: StationService) -> None:
    async with Listener(_app(service)) as listener, asyncio.timeout(20):
        url = f"http://127.0.0.1:{listener.port}/api"
        status, _, types = await call(url, "GET", f"/procedure-types/{service.station.info.id}")
        found = await call(url, "GET", "/metadata-schemas/voxel-imaging/1")
        missing = await call(url, "GET", "/metadata-schemas/voxel-imaging/2")
        on_the_service = await call(service.url, "GET", "/metadata-schemas")

    assert (status, [(kind["id"], kind["version"]) for kind in types]) == (200, [("voxel-imaging", 1)])
    assert found[0] == 200
    assert "notes" in found[2]["properties"]
    assert missing[0] == 404
    assert on_the_service[0] == 404  # the station service does not read the hub


@pytest.mark.slow
async def test_a_session_opens_and_a_device_changes_over_http_and_the_feed_shows_both(service: StationService) -> None:
    prefix = f"stations.{service.station.info.id}"
    async with asyncio.timeout(20), aclosing(state_messages(service.url)) as messages:
        before = await anext(messages)
        listed = await call(service.url, "GET", "/instruments")
        opened = await call(service.url, "POST", "/sessions", {"instrument": "bench"})
        changed = await call(
            service.url, "PATCH", f"/sessions/{opened[2]['id']}/instrument/devices/camera", {"exposure_time_ms": 12.5}
        )
        kept, exposure = before, f"{prefix}.session.instrument.devices.camera.props.exposure_time_ms"
        while not (isinstance(value := kept.topics.get(exposure), dict) and value.get("value") == 12.5):
            kept = kept.merge(await anext(messages))

    assert before.topics[f"{prefix}.status"] == "idle"
    assert listed[0] == 200
    assert set(listed[2]["bench"]) == {"id", "group"}
    assert opened[0] == 201
    assert opened[2]["instrument_name"] == "bench"
    assert opened[1]["vxl-feed-cursor"].startswith('"')
    assert changed[0] == 200
    assert kept.topics[f"{prefix}.session.info"] == opened[2]


@pytest.mark.slow
async def test_instrument_queries_and_commands_use_the_declared_intent(service: StationService) -> None:
    info = await service.station.open_session("bench")
    url = f"{service.url}/sessions/{info.id}/instrument"
    first = await call(url, "GET", "")
    assert "main" in first[2]["state"]["profiles"]
    assert "vxl-feed-cursor" not in first[1]
    query = await call(url, "GET", "/queries/acquisition_folders?" + urlencode({"args": json.dumps({"name": "beads"})}))
    assert query[0] == 200
    assert "beads" in query[2]["run"]
    assert (await call(url, "GET", "/queries/acquisition_folders?args=bad"))[0] == 422
    assert (await call(url, "GET", "/queries/start_run"))[0] == 404
    assert (await call(url, "POST", "/commands/stage_position"))[0] == 404
    assert (await call(url, "GET", "/devices/camera/queries/dropped"))[0] == 200
    assert (await call(url, "POST", "/devices/camera/commands/dropped"))[0] == 404
    assert (await call(url, "GET", "/devices/x_axis/queries/move_to"))[0] == 404
    assert (await call(url, "POST", "/devices/x_axis/commands/halt"))[0] == 204


@pytest.mark.slow
async def test_an_inspection_gives_the_content_of_the_files_and_refusals_answer_as_problems(
    service: StationService,
) -> None:
    found = await call(service.url, "GET", "/instruments/bench")
    missing = await call(service.url, "GET", "/instruments/nothing")
    no_session = await call(service.url, "GET", f"/sessions/{uuid4()}/instrument")
    unknown = await call(service.url, "POST", "/sessions", {"instrument": "nope"})
    info = await service.station.open_session("bench")
    busy = await call(service.url, "POST", "/sessions", {"instrument": "bench"})
    no_device = await call(
        service.url, "PATCH", f"/sessions/{info.id}/instrument/devices/nope", {"exposure_time_ms": 1}
    )
    no_route = await call(service.url, "GET", "/nowhere")

    assert (found[0], found[2]["problems"]) == (200, [])
    assert ("id" in found[2]["files"]["rig"]["data"], "name" in found[2]["files"]["rig"]["data"]) == (True, False)
    assert found[2]["files"]["state"] == {"data": None, "model": None}
    refusals = (missing, no_session, unknown, busy, no_device, no_route)
    assert [answer[0] for answer in refusals] == [404, 404, 404, 409, 404, 404]
    for answer in refusals:
        assert answer[1]["content-type"] == "application/problem+json"
        assert answer[2]["status"] == answer[0]
        assert answer[2]["detail"]


@pytest.mark.slow
async def test_a_device_refusal_answers_with_the_reason_of_each_refused_property(service: StationService) -> None:
    info = await service.station.open_session("bench")

    refused = await call(
        service.url, "PATCH", f"/sessions/{info.id}/instrument/devices/camera", {"no_such_property": 1}
    )

    message = "Unknown property: no_such_property"
    assert (refused[0], refused[2]["detail"]) == (422, "'camera' refused 'no_such_property'.")
    assert [(issue["code"], issue["loc"], issue["cause"]) for issue in refused[2]["errors"]] == [
        ("request.rejected", ["no_such_property"], [{"type": "AttributeError", "message": message}])
    ]


@pytest.mark.slow
async def test_stale_requests_cannot_reach_or_close_a_reopened_instrument(service: StationService) -> None:
    first = await service.station.open_session("bench")
    url = f"{service.url}/sessions/{first.id}"
    assert (await call(url, "GET", ""))[2] == first.model_dump(mode="json")
    assert (await call(url, "DELETE", ""))[0] == 204
    current = await service.station.open_session("bench")
    assert (await call(url, "GET", "/instrument"))[0] == 404
    assert (await call(url, "POST", "/instrument/commands/start_run"))[0] == 404
    assert (await call(url, "DELETE", ""))[0] == 404
    assert service.station.require_session(current.id).info == current


@pytest.mark.slow
async def test_a_window_reaches_the_station_through_its_server(service: StationService) -> None:
    prefix = f"stations.{service.station.info.id}"

    async with Listener(_app(service)) as listener, asyncio.timeout(20):
        url = f"http://127.0.0.1:{listener.port}/api/stations/{service.station.info.id}"
        async with aclosing(state_messages(url)) as messages:
            opened = await call(url, "POST", "/sessions", {"instrument": "bench"})
            kept = await anext(messages)
            while f"{prefix}.session.info" not in kept.topics:
                kept = kept.merge(await anext(messages))
        lines = await call(url, "GET", "/logs")
        assert (await call(url, "GET", ""))[2]["session"] == opened[2]
        assert opened[1]["location"] == f"/api/stations/{service.station.info.id}/sessions/{opened[2]['id']}"
        assert (await call(url, "GET", f"/sessions/{opened[2]['id']}/instrument/interface"))[0] == 200

    assert opened[0] == 201
    assert "vxl-feed-cursor" in opened[1]
    assert kept.topics[f"{prefix}.session.info"] == opened[2]
    assert kept.cursor.stream_id == opened[1]["vxl-feed-cursor"].strip('"').split(":")[0]
    assert lines[0] == 200


@pytest.mark.slow
async def test_an_operation_is_kept_with_its_operator_and_the_hub_can_read_it_in_pages(service: StationService) -> None:
    async with Listener(_app(service)) as listener, asyncio.timeout(20):
        url = f"http://127.0.0.1:{listener.port}/api/stations/{service.station.info.id}"
        added = await call(url, "POST", "/people", {"name": "Jane Doe"})
        jane = added[2]["id"]
        open_ = ("POST", "/sessions", {"instrument": "bench"})
        not_an_id = await call(url, *open_, {"Vxl-Operator": "nobody", "Vxl-Operator-Name": "Nobody"})
        no_name = await call(url, *open_, {"Vxl-Operator": "h123456789abcdefghjkmnpqrs"})
        await call(url, *open_, {"Vxl-Operator": jane, "Vxl-Operator-Name": "Jane%20Doe"})
        # a person whom another station added, and this one has not received from the hub yet
        await call(url, *open_, {"Vxl-Operator": "g123456789abcdefghjkmnpqrs", "Vxl-Operator-Name": "Kim%20Ro"})
        await call(url, "GET", "/instruments")
    records = DatabaseReader(service.db.path, RECORDS_SCHEMA)

    operations = STATION_RECORD_TABLES.page(records, PageRequest(table="operations", after_seq=0, limit=10))
    cursors = await asyncio.to_thread(STATION_RECORD_TABLES.cursors, records)

    assert added[0] == 202  # the outbox sends it to the hub
    assert (not_an_id[0], no_name[0]) == (422, 422)
    assert not_an_id[2]["errors"][0]["code"] == "request.rejected"  # problem details, like every failure
    assert len(operations.items) == 2  # the 2 opens; the hub keeps the add, and a read or a refused call is not kept
    kept, by_kim = operations.items
    assert isinstance(by_kim, dict)
    assert (by_kim["operator_id"], by_kim["operator_name"]) == ("g123456789abcdefghjkmnpqrs", "Kim Ro")
    assert isinstance(kept, dict)
    assert (kept["operator_id"], kept["operator_name"]) == (jane, "Jane Doe")
    assert (kept["method"], kept["path"], kept["status"]) == ("POST", "/sessions", 201)
    assert json.loads(str(kept["body"])) == {"instrument": "bench"}  # the row as stored, for the hub's replica
    assert cursors["operations"].seq == by_kim["change_seq"]  # the end moved it on, so the hub sees the end
    assert {cursor.stream_id for cursor in cursors.values()} == {service.db.database_id}
    assert operations.next_after_seq is None
    request = PageRequest(table="operations", after_seq=cursors["operations"].seq, limit=10)
    assert STATION_RECORD_TABLES.page(records, request).items == []


@pytest.mark.slow
async def test_the_routes_of_an_instrument_work_in_any_app_and_describe_themselves(service: StationService) -> None:
    await service.station.open_session("bench")
    app = FastAPI()
    answer_failures(app)

    async with _lend(service) as instrument:
        app.include_router(instrument_routes, prefix="/bench")
        app.dependency_overrides[get_instrument] = lambda: instrument
        async with Listener(app) as listener:
            url = f"http://127.0.0.1:{listener.port}/bench"
            edit = {"profile_id": "main", "label": "no station"}
            edited = await call(url, "POST", "/commands/update_profile", edit)
            view = await call(url, "GET", "")
            missing = await call(url, "POST", "/commands/update_profile", {**edit, "profile_id": "nope"})
            refused = await call(url, "POST", "/commands/update_profile", {**edit, "label": 5})
            page = await call(url, "GET", "/interface")

    assert (view[0], edited[0], missing[0], refused[0], page[0]) == (200, 204, 404, 422, 200)
    assert missing[2]["errors"][0]["code"] == "profile.not_found"
    assert view[2]["state"]["profiles"]["main"]["label"] == "no station"
    assert (missing[1]["content-type"], refused[1]["content-type"]) == ("application/problem+json",) * 2
    assert "label" in refused[2]["detail"], refused[2]
    assert page[2]["operations"]["update_profile"]["intent"] == "update"


@pytest.mark.slow
async def test_an_operation_that_gives_back_an_id_answers_it_as_text(service: StationService) -> None:
    info = await service.station.open_session("bench")

    started = await call(service.url, "POST", f"/sessions/{info.id}/instrument/commands/start_run")

    assert (started[0], started[2]) == (200, str(UUID(int=42)))


@pytest.mark.slow
async def test_the_live_image_zooms_and_a_request_that_cannot_apply_gets_the_status_that_says_why(
    service: StationService,
) -> None:
    rig = TEMPLATE["rig"]
    optics = {**rig["optics"], "specimen": {"to": "objective"}, "objective": {"to": "camera"}}
    parts = {"objective": {"target": "vxl.parts.Objective", "magnification": 10}}
    await service.station.create_instrument("zoom", {**TEMPLATE, "rig": {**rig, "optics": optics, "parts": parts}})
    info = await service.station.open_session("zoom")
    async with asyncio.timeout(20):
        while True:
            async with _lend(service) as instrument:
                if instrument.view.value.live.planes:
                    break
            await asyncio.sleep(0.05)
    viewport = f"/sessions/{info.id}/instrument/commands/update_viewport"

    zoomed = await call(service.url, "POST", viewport, {"cameras": ["camera"], "box": [0, 0, 5, 5]})
    whole = await call(service.url, "POST", viewport, {"cameras": ["camera"], "box": None})
    no_plane = await call(service.url, "POST", viewport, {"cameras": ["nope"], "box": None})
    not_json = await call(
        service.url, "PATCH", f"/sessions/{info.id}/instrument/devices/camera", {"exposure_time_ms": float("nan")}
    )
    busy = await call(service.url, "POST", f"/sessions/{info.id}/instrument/commands/stop_run")
    slash = await call(service.url, "GET", f"/sessions/{info.id}/instrument/")
    no_method = await call(service.url, "DELETE", f"/sessions/{info.id}/instrument/devices/camera")

    answers = (zoomed, whole, no_plane, not_json, busy, slash, no_method)
    assert [answer[0] for answer in answers] == [204, 204, 422, 422, 409, 404, 405]
    assert no_plane[2]["detail"] == "nope do not lie in 1 plane."
    assert "finite" in not_json[2]["detail"]
    assert busy[2]["detail"] == "the run holds the camera"
    assert "location" not in slash[1]
    assert "allow" in no_method[1]


@pytest.mark.slow
async def test_a_second_service_of_the_same_station_is_refused_and_ends_no_acquisition(service: StationService) -> None:
    running = Acquisition(
        id=uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
        host="rig",
        created_at=dt.datetime.now(tz=dt.UTC),
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": "bench"},
        instrument_state={"metadata_schema": MetadataSchemaChoice.imaging().model_dump(mode="json")},
        visits=[Visit(task="a", profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}})],
    )
    await service.recorder.save(running, write_file=False)
    port = int(service.url.split(":")[2].split("/")[0])

    # Each OS words the message its own way, but each gives the error number.
    with pytest.raises(OSError, match=rf"\[Errno {errno.EADDRINUSE}\]"):
        await StationService(service.station.settings, port=port).__aenter__()

    db = service.db
    assert (await db.read(db.acquisitions.get, running.id)).result is None
