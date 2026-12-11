"""Tests for the station service: its HTTP operations and its feed, over real sockets on a local port."""

import asyncio
import datetime as dt
import errno
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from rigup.interface import OperationInfo
from starlette.exceptions import HTTPException
from starlette.requests import Request
from vxlib.vector import Transform, Vec3D

from vxl.records import Acquisition, Image, Operator, Visit
from vxl.settings import StationSettings, VoxelSettings
from vxl.storage import StorageSpec
from vxl.web.listener import Listener
from vxl.web.problems import ProblemDetails
from vxl.web.server import RecordPages, Server
from vxl.web.station.instrument import InstrumentRouter
from vxl.web.station.service import StationService

from .support import TEMPLATE, call, state_messages

SCOPE = VoxelSettings(id="a123456789abcdefghjkmnpqrs", station=StationSettings(name="scope"))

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


@pytest.mark.slow
async def test_the_metadata_forms_of_the_station_are_listed_over_http(service: StationService) -> None:
    async with asyncio.timeout(20):
        status, _, forms = await call(service.url, "GET", "/metadata-forms")

    assert (status, list(forms)) == (200, ["Base"])
    assert forms["Base"]["path"] == "vxl.metadata.ExperimentMetadata"
    assert "notes" in forms["Base"]["schema"]["properties"]


@pytest.mark.slow
async def test_a_session_opens_and_a_device_changes_over_http_and_the_feed_shows_both(service: StationService) -> None:
    prefix = f"stations.{service.station.info.id}"
    async with asyncio.timeout(20), aclosing(state_messages(service.url)) as messages:
        before = await anext(messages)
        listed = await call(service.url, "GET", "/instruments")
        opened = await call(service.url, "POST", "/session:open", {"instrument": "bench"})
        changed = await call(service.url, "PATCH", "/instrument/devices/camera", {"exposure_time_ms": 12.5})
        kept, exposure = before, f"{prefix}.instrument.devices.camera.props.exposure_time_ms"
        while not (isinstance(value := kept.topics.get(exposure), dict) and value.get("value") == 12.5):
            kept = kept.merge(await anext(messages))

    assert before.topics[f"{prefix}.status"] == "idle"
    assert listed[0] == 200
    assert listed[2]["bench"]["problems"] == []
    assert opened[0] == 200
    assert opened[2]["instrument_name"] == "bench"
    assert opened[1]["vxl-feed-cursor"].startswith('"')
    assert changed[0] == 200
    assert kept.topics[f"{prefix}.session"] == opened[2]


@pytest.mark.slow
async def test_a_read_carries_a_tag_and_answers_304_when_nothing_changed(service: StationService) -> None:
    await call(service.url, "POST", "/session:open", {"instrument": "bench"})

    first = await call(service.url, "GET", "/instrument/state/profiles")
    again = await call(service.url, "GET", "/instrument/state/profiles", headers={"If-None-Match": first[1]["etag"]})
    one = await call(service.url, "GET", "/instrument/state/profiles/main")
    edit = {"label": "first light"}
    stale = await call(service.url, "PATCH", "/instrument/state/profiles/main", edit, {"If-Match": '"old"'})
    fresh = await call(service.url, "PATCH", "/instrument/state/profiles/main", edit, {"If-Match": one[1]["etag"]})

    assert (first[0], again[0], one[0], stale[0], fresh[0]) == (200, 304, 200, 412, 200)
    assert "main" in first[2]
    assert "vxl-feed-cursor" not in first[1]
    assert fresh[2]["label"] == "first light"
    assert fresh[1]["etag"] != one[1]["etag"]


@pytest.mark.slow
async def test_an_inspection_gives_the_content_of_the_files_and_refusals_answer_as_problems(
    service: StationService,
) -> None:
    found = await call(service.url, "GET", "/instruments/bench:inspect")
    missing = await call(service.url, "GET", "/instruments/nothing:inspect")
    no_session = await call(service.url, "GET", "/instrument/state/profiles")
    unknown = await call(service.url, "POST", "/session:open", {"instrument": "nope"})
    await call(service.url, "POST", "/session:open", {"instrument": "bench"})
    busy = await call(service.url, "POST", "/session:open", {"instrument": "bench"})
    no_device = await call(service.url, "PATCH", "/instrument/devices/nope", {"exposure_time_ms": 1})
    no_route = await call(service.url, "GET", "/nowhere")

    assert (found[0], found[2]["problems"]) == (200, [])
    assert ("id" in found[2]["files"]["rig"]["data"], "name" in found[2]["files"]["rig"]["data"]) == (True, False)
    assert found[2]["files"]["state"] == {"data": None, "model": None}
    refusals = (missing, no_session, unknown, busy, no_device, no_route)
    assert [answer[0] for answer in refusals] == [404, 409, 404, 409, 404, 404]
    for answer in refusals:
        assert answer[1]["content-type"] == "application/problem+json"
        assert answer[2]["status"] == answer[0]
        assert answer[2]["detail"]


@pytest.mark.slow
async def test_closing_the_session_closes_the_instrument_routes(service: StationService) -> None:
    await call(service.url, "POST", "/session:open", {"instrument": "bench"})

    closed = await call(service.url, "POST", "/session:close")
    after = await call(service.url, "GET", "/instrument/state/profiles")

    assert (closed[0], after[0]) == (204, 409)


@pytest.mark.slow
async def test_a_window_reaches_the_station_through_its_server(service: StationService) -> None:
    prefix = f"stations.{service.station.info.id}"
    server = Server(service.url, records=service.station.records.path)

    async with server, Listener(server.app) as listener, asyncio.timeout(20):
        url = f"http://127.0.0.1:{listener.port}/api/stations/{service.station.info.id}"
        async with aclosing(state_messages(url)) as messages:
            opened = await call(url, "POST", "/session:open", {"instrument": "bench"})
            kept = await anext(messages)
            while f"{prefix}.session" not in kept.topics:
                kept = kept.merge(await anext(messages))
        lines = await call(url, "GET", "/logs")

    assert opened[0] == 200
    assert "vxl-feed-cursor" in opened[1]
    assert kept.topics[f"{prefix}.session"] == opened[2]
    assert kept.cursor.stream_id == opened[1]["vxl-feed-cursor"].strip('"').split(":")[0]
    assert lines[0] == 200


@pytest.mark.slow
async def test_an_operation_is_kept_with_its_operator_and_the_lab_can_read_it_in_pages(service: StationService) -> None:
    server = Server(service.url, records=service.station.records.path)
    async with server, Listener(server.app) as listener, asyncio.timeout(20):
        url = f"http://127.0.0.1:{listener.port}/api/stations/{service.station.info.id}"
        await call(url, "POST", "/session:open", {"instrument": "bench"}, {"Vxl-Operator": "Jane%20Doe"})
        await call(url, "GET", "/instruments")
    service.station.records.operations.flush()
    pages = RecordPages(service.station.records.path)

    operations = pages.page("operations", 0, 10)
    cursors = pages.cursors()

    assert len(operations.items) == 1  # a read is not kept
    kept = operations.items[0]
    assert isinstance(kept, dict)
    assert kept["operator"] == "local:Jane Doe"  # a window gives a name, never an id
    assert (kept["method"], kept["path"], kept["status"]) == ("POST", "/session:open", 200)
    assert kept["body"] == {"instrument": "bench"}
    assert cursors["operations"].seq == kept["change_seq"]  # the end moved it on, so the lab sees the end
    assert {cursor.stream_id for cursor in cursors.values()} == {service.station.records.database_id}
    assert pages.page("operations", cursors["operations"].seq, 10).items == []


@pytest.mark.slow
async def test_the_routes_of_an_instrument_work_in_any_app_and_describe_themselves(service: StationService) -> None:
    session = await service.station.open_session("bench")
    app = FastAPI()
    ProblemDetails.install(app, InstrumentRouter.statuses)

    async with service.station.instrument(session.id) as instrument:
        app.include_router(InstrumentRouter(instrument), prefix="/bench")
        async with Listener(app) as listener:
            url = f"http://127.0.0.1:{listener.port}/bench"
            profiles = await call(url, "GET", "/state/profiles")
            edited = await call(url, "PATCH", "/state/profiles/main", {"label": "no station"})
            missing = await call(url, "PATCH", "/state/profiles/nope", {"label": "x"})
            refused = await call(url, "PATCH", "/state/profiles/main", {"label": 5})
            page = await call(url, "GET", "/openapi.json")

    assert (profiles[0], edited[0], missing[0], refused[0], page[0]) == (200, 200, 404, 422, 200)
    assert edited[2]["label"] == "no station"
    assert (missing[1]["content-type"], refused[1]["content-type"]) == ("application/problem+json",) * 2
    assert "label" in refused[2]["detail"], refused[2]
    assert "/state/profiles/{profile_id}" in page[2]["paths"]
    assert "patch" in page[2]["paths"]["/state/profiles/{profile_id}"]
    assert "ProblemDetails" in page[2]["components"]["schemas"]


_STORAGE_QUERY = OperationInfo(
    name="space",
    label="Space",
    intent="query",
    params={
        "properties": {
            "storage": {"$ref": "#/$defs/StorageSpec"},
            "filters": {"type": "array", "items": {"anyOf": [{"$ref": "#/$defs/Filter"}, {"type": "null"}]}},
            "name": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
        }
    },
)


def _query(text: str) -> dict[str, object]:
    request = Request({"type": "http", "query_string": text.encode(), "headers": []})
    return InstrumentRouter._query(request, _STORAGE_QUERY)


def test_a_query_takes_an_object_or_a_list_of_objects_as_json_and_the_rest_as_text() -> None:
    found = _query("storage=%7B%22remote%22%3Anull%7D&filters=%5B%7B%22a%22%3A1%7D%5D&name=%7Bbraces%7D&tags=a&tags=b")

    assert found == {"storage": {"remote": None}, "filters": [{"a": 1}], "name": "{braces}", "tags": ["a", "b"]}


@pytest.mark.parametrize("text", ["storage=%7Bnope", "storage=NaN"])
def test_a_query_refuses_an_object_that_is_not_json(text: str) -> None:
    with pytest.raises(HTTPException) as caught:
        _query(text)

    assert caught.value.status_code == 422
    assert "'storage' is not JSON" in caught.value.detail


@pytest.mark.slow
async def test_an_operation_that_gives_back_an_id_answers_it_as_text(service: StationService) -> None:
    await call(service.url, "POST", "/session:open", {"instrument": "bench"})

    started = await call(service.url, "POST", "/instrument/run:start")

    assert (started[0], started[2]) == (200, str(UUID(int=42)))


@pytest.mark.slow
async def test_the_live_image_zooms_and_a_request_that_cannot_apply_gets_the_status_that_says_why(
    service: StationService,
) -> None:
    rig = TEMPLATE["rig"]
    optics = {**rig["optics"], "specimen": {"to": "objective"}, "objective": {"to": "camera"}}
    parts = {"objective": {"target": "vxl.parts.Objective", "magnification": 10}}
    await service.station.create_instrument("zoom", {**TEMPLATE, "rig": {**rig, "optics": optics, "parts": parts}})
    session = await service.station.open_session("zoom")
    async with asyncio.timeout(20):
        while True:
            async with service.station.instrument(session.id) as instrument:
                if instrument.view.value.live.planes:
                    break
            await asyncio.sleep(0.05)
    viewport = "/instrument/viewport:update"
    exposure = {"exposure_time_ms": 5.0}

    zoomed = await call(service.url, "POST", viewport, {"cameras": ["camera"], "box": [0, 0, 5, 5]})
    whole = await call(service.url, "POST", viewport, {"cameras": ["camera"], "box": None})
    no_plane = await call(service.url, "POST", viewport, {"cameras": ["nope"], "box": None})
    not_json = await call(service.url, "PATCH", "/instrument/devices/camera", {"exposure_time_ms": float("nan")})
    stale = await call(service.url, "PATCH", "/instrument/devices/camera", exposure, {"If-Match": '"old"'})
    busy = await call(service.url, "POST", "/instrument/run:stop")
    slash = await call(service.url, "GET", "/instrument/state/profiles/")
    no_method = await call(service.url, "DELETE", "/instrument/state/profiles/main")

    answers = (zoomed, whole, no_plane, not_json, stale, busy, slash, no_method)
    assert [answer[0] for answer in answers] == [204, 204, 422, 400, 412, 409, 404, 405]
    assert no_plane[2]["detail"] == "nope do not lie in 1 plane"
    assert "NaN" in not_json[2]["detail"]
    assert busy[2]["detail"] == "the run holds the camera"
    assert "location" not in slash[1]
    assert "PATCH" in no_method[1]["allow"]


@pytest.mark.slow
async def test_a_second_service_of_the_same_station_is_refused_and_ends_no_acquisition(service: StationService) -> None:
    running = Acquisition(
        id=uuid4(),
        operator=Operator(id="local:ana", name="ana"),
        host="rig",
        created_at=dt.datetime.now(tz=dt.UTC),
        storage=StorageSpec(),
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": "bench"},
        instrument_state={},
        visits=[Visit(task="a", profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}})],
    )
    await service.station.records.acquisitions.save(running, write_file=False)
    port = int(service.url.split(":")[2].split("/")[0])

    # Each OS words the message its own way, but each gives the error number.
    with pytest.raises(OSError, match=rf"\[Errno {errno.EADDRINUSE}\]"):
        await StationService(service.station.settings, port=port).__aenter__()

    assert await service.station.records.acquisitions.interrupt_open() == [running.id]
