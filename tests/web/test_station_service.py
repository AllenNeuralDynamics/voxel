"""Tests for the station service: its HTTP operations and its feed, over real sockets on a local port."""

import asyncio
import datetime as dt
import errno
import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from rigup.interface import OperationInfo
from starlette.requests import Request
from vxl_core.acquisition import Acquisition, Image, Operator, Visit
from vxl_core.errors import RejectedError
from vxl_core.storage import StorageSpec
from vxlib.vector import Transform, Vec3D

from vxl.lab import lab_records
from vxl.settings import LabSettings, StationSettings, VoxelSettings
from vxl.web.listener import Listener
from vxl.web.problems import ProblemDetails
from vxl.web.server import Server
from vxl.web.station import InstrumentRouter, StationService
from vxl.web.uplink import PageRequest, RecordPages

from .support import TEMPLATE, call, state_messages

SCOPE = VoxelSettings(id="a123456789abcdefghjkmnpqrs", lab=LabSettings(), station=StationSettings(name="scope"))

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


def _server(service: StationService) -> Server:
    """The server of the station of ``service``, which runs the lab of ``voxel.yaml``."""
    return Server(
        SCOPE, lab=lab_records(SCOPE), stations=service.station.records.path.parent.parent, station=service.url
    )


@pytest.mark.slow
async def test_the_metadata_types_of_the_station_are_listed_by_its_server(service: StationService) -> None:
    async with _server(service) as server, Listener(server.app) as listener, asyncio.timeout(20):
        url = f"http://127.0.0.1:{listener.port}/api/stations/{service.station.info.id}"
        status, _, types = await call(url, "GET", "/metadata-schemas")
        found = await call(url, "GET", "/metadata-schemas/voxel-imaging/1")
        missing = await call(url, "GET", "/metadata-schemas/voxel-imaging/2")
        on_the_service = await call(service.url, "GET", "/metadata-schemas")

    assert (status, [(kind["id"], kind["version"]) for kind in types]) == (200, [("voxel-imaging", 1)])
    assert found[0] == 200
    assert "notes" in found[2]["properties"]
    assert missing[0] == 404
    assert on_the_service[0] == 404  # the station service does not read the lab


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
async def test_a_device_refusal_answers_with_the_reason_of_each_refused_property(service: StationService) -> None:
    await call(service.url, "POST", "/session:open", {"instrument": "bench"})

    refused = await call(service.url, "PATCH", "/instrument/devices/camera", {"no_such_property": 1})

    message = "Unknown property: no_such_property"
    assert (refused[0], refused[2]["detail"]) == (422, "'camera' refused 'no_such_property'.")
    assert [(issue["code"], issue["loc"], issue["cause"]) for issue in refused[2]["errors"]] == [
        ("request.rejected", ["no_such_property"], [{"type": "AttributeError", "message": message}])
    ]


@pytest.mark.slow
async def test_closing_the_session_closes_the_instrument_routes(service: StationService) -> None:
    await call(service.url, "POST", "/session:open", {"instrument": "bench"})

    closed = await call(service.url, "POST", "/session:close")
    after = await call(service.url, "GET", "/instrument/state/profiles")

    assert (closed[0], after[0]) == (204, 409)


@pytest.mark.slow
async def test_a_window_reaches_the_station_through_its_server(service: StationService) -> None:
    prefix = f"stations.{service.station.info.id}"

    async with _server(service) as server, Listener(server.app) as listener, asyncio.timeout(20):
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
    async with _server(service) as server, Listener(server.app) as listener, asyncio.timeout(20):
        url = f"http://127.0.0.1:{listener.port}/api/stations/{service.station.info.id}"
        added = await call(url, "POST", "/people", {"name": "Jane Doe"})
        jane = added[2]["id"]
        open_ = ("POST", "/session:open", {"instrument": "bench"})
        not_an_id = await call(url, *open_, {"Vxl-Operator": "nobody", "Vxl-Operator-Name": "Nobody"})
        no_name = await call(url, *open_, {"Vxl-Operator": "h123456789abcdefghjkmnpqrs"})
        await call(url, *open_, {"Vxl-Operator": jane, "Vxl-Operator-Name": "Jane%20Doe"})
        # a person whom another station added, and this one has not received from the lab yet
        await call(url, *open_, {"Vxl-Operator": "g123456789abcdefghjkmnpqrs", "Vxl-Operator-Name": "Kim%20Ro"})
        await call(url, "GET", "/instruments")
    service.station.records.operations.flush()
    pages = RecordPages(service.station.records.path)

    operations = pages.page(PageRequest(table="operations", after_seq=0, limit=10))
    cursors = pages.cursors()

    assert (added[0], added[2]["pending"]) == (202, True)  # the outbox sends it to the lab
    assert (not_an_id[0], no_name[0]) == (422, 422)
    assert not_an_id[2]["errors"][0]["code"] == "request.rejected"  # problem details, like every failure
    assert len(operations.items) == 2  # the 2 opens; the lab keeps the add, and a read or a refused call is not kept
    kept, by_kim = operations.items
    assert isinstance(by_kim, dict)
    assert (by_kim["operator_id"], by_kim["operator_name"]) == ("g123456789abcdefghjkmnpqrs", "Kim Ro")
    assert isinstance(kept, dict)
    assert (kept["operator_id"], kept["operator_name"]) == (jane, "Jane Doe")
    assert (kept["method"], kept["path"], kept["status"]) == ("POST", "/session:open", 200)
    assert json.loads(str(kept["body_json"])) == {"instrument": "bench"}  # the row as stored, for the lab's copy
    assert cursors["operations"].seq == by_kim["change_seq"]  # the end moved it on, so the lab sees the end
    assert {cursor.stream_id for cursor in cursors.values()} == {service.station.records.database_id}
    assert operations.next_after_seq is None
    assert pages.page(PageRequest(table="operations", after_seq=cursors["operations"].seq, limit=10)).items == []


@pytest.mark.slow
async def test_the_routes_of_an_instrument_work_in_any_app_and_describe_themselves(service: StationService) -> None:
    session = await service.station.open_session("bench")
    app = FastAPI()
    ProblemDetails.install(app)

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
    assert missing[2]["errors"][0]["code"] == "request.not_found"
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
    with pytest.raises(RejectedError) as caught:
        _query(text)

    found = [(problem.msg, problem.loc) for problem in caught.value.problems]
    assert found == [("'storage' is not JSON.", ("storage",))]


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
    parts = {"objective": {"target": "vxl_core.parts.Objective", "magnification": 10}}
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
    assert [answer[0] for answer in answers] == [204, 204, 422, 422, 412, 409, 404, 405]
    assert no_plane[2]["detail"] == "nope do not lie in 1 plane."
    assert "NaN" in not_json[2]["errors"][0]["cause"][0]["message"]
    assert stale[2]["errors"][0]["code"] == "request.stale"
    assert busy[2]["detail"] == "the run holds the camera"
    assert "location" not in slash[1]
    assert "PATCH" in no_method[1]["allow"]


@pytest.mark.slow
async def test_a_second_service_of_the_same_station_is_refused_and_ends_no_acquisition(service: StationService) -> None:
    running = Acquisition(
        id=uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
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
