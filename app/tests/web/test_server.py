"""Tests for the server, from outside: a small service behind it, and readers and HTTP calls in front of it."""

import asyncio
import datetime as dt
import http.client
import json
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import aclosing, closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit
from uuid import uuid4

import pytest
from fastapi import FastAPI
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from vxl_app.api.feed import FEED_CLOSED, FeedPublisher, FrameMessage, StateMessage
from vxl_app.api.transport import Connection, ConnectionClosedError, Listener, WebSocketTransport
from vxl_app.hub.db import HubDatabase
from vxl_app.server.app import api_schema, create_app
from vxl_app.settings import HubSettings, StationComputer, StationSettings
from vxl_app.station.db import NewLogEntry, StationDatabase
from vxlib.domain.machine import MachineSettings
from vxlib.domain.metadata import MetadataSchemaChoice, Operator
from vxlib.imaging import Transform
from vxlib.vector import Vec3D

from vxl.acquisition import Acquisition, Image, Visit

from .support import state_messages, until_closed

_TRANSFORM = Transform(
    Vec3D(z=0.0, y=0.0, x=0.0),
    (Vec3D(z=1.0, y=0.0, x=0.0), Vec3D(z=0.0, y=1.0, x=0.0), Vec3D(z=0.0, y=0.0, x=1.0)),
    (2, 4, 4),
)


_WS = WebSocketTransport()
_ID = "a123456789abcdefghjkmnpqrs"
_SETTINGS = StationComputer(machine=MachineSettings(id=_ID), station=StationSettings(name="bench 2", hub=HubSettings()))


def _app(stations: Path, station: str, *, data: Path | None = None, web: Path | None = None) -> FastAPI:
    """A server that runs its own hub in ``stations``, in front of the station service at ``station``."""
    hub = HubDatabase(stations / "hub.sqlite3")
    return create_app(_SETTINGS, hub=hub, stations=stations, station=station, data=data, web=web)


@dataclass
class _Front:
    """A server in front of a small service: the service's publisher and records, and the server's address."""

    publisher: FeedPublisher
    db: StationDatabase
    url: str


async def _echo(request: Request) -> JSONResponse:
    """The service's 1 HTTP route: it answers what it was asked."""
    asked = {
        "method": request.method,
        "path": request.scope["raw_path"].decode(),
        "query": request.url.query,
        "body": (await request.body()).decode(),
        "if_match": request.headers.get("if-match"),
    }
    return JSONResponse(asked, status_code=202, headers={"ETag": '"v1"', "Vxl-Feed-Cursor": '"a:1"'})


@pytest.fixture
async def front(tmp_path: Path) -> AsyncIterator[_Front]:
    publisher = FeedPublisher(f"stations.{_ID}")
    routes = [
        *publisher.routes(_WS, f"/api/stations/{_ID}"),
        Route(f"/api/stations/{_ID}/{{path:path}}", _echo, methods=["PATCH"]),
    ]
    with closing(StationDatabase(tmp_path / _ID / "records.sqlite3")) as db:
        (tmp_path / "store").mkdir()
        (tmp_path / "web").mkdir()
        (tmp_path / "web" / "index.html").write_text("<html>the app</html>")
        (tmp_path / "web" / "app.js").write_text("run()")
        async with Listener(Starlette(routes=routes)) as upstream:
            station = f"http://127.0.0.1:{upstream.port}/api/stations/{_ID}"
            app = _app(tmp_path, station, data=tmp_path / "store", web=tmp_path / "web")
            async with Listener(app) as listener:
                await (await _open(f"http://127.0.0.1:{listener.port}/api/stations/{_ID}/feed/state"))[0].close()
                yield _Front(publisher, db, f"http://127.0.0.1:{listener.port}")


def _request(url: str, method: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    address = urlsplit(url)
    connection = http.client.HTTPConnection(address.netloc)
    target = address.path + (f"?{address.query}" if address.query else "")
    connection.request(method, target, body=body, headers=headers)
    answer = connection.getresponse()
    content = answer.read()
    connection.close()
    return answer.status, {name.lower(): value for name, value in answer.getheaders()}, content


async def call(
    url: str, method: str = "GET", body: bytes | None = None, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, str], bytes]:
    """1 HTTP request: the status, the headers and the body of the answer."""
    return await asyncio.to_thread(_request, url, method, body, headers or {})


@pytest.mark.slow
async def test_a_reader_gets_the_feed_of_the_service_with_its_own_cursors(front: _Front) -> None:
    front.publisher.publish({"status": "idle"})
    async with asyncio.timeout(10), aclosing(state_messages(f"{front.url}/api/stations/{_ID}")) as messages:
        kept = await anext(messages)
        while f"stations.{_ID}.status" not in kept.topics:  # a reader can be there before the service's first message
            kept = kept.merge(await anext(messages))
        front.publisher.publish({"status": "active"})
        change = await anext(messages)

    assert kept.full
    assert kept.topics == {f"stations.{_ID}.status": "idle"}
    assert (change.full, change.topics) == (False, {f"stations.{_ID}.status": "active"})
    assert change.cursor == front.publisher.state.snapshot().cursor


@pytest.mark.slow
async def test_a_frame_passes_unopened_and_keeps_its_link_to_the_state(front: _Front) -> None:
    frame = bytes(range(256)) * 100

    async def first_frame(reader: Connection) -> FrameMessage:
        """The first message with a frame: the first message of a reader is full, and may have none."""
        async for packet in reader:
            if isinstance(packet, bytes) and (message := FrameMessage.from_wire(packet)).topics:
                return message
        raise ConnectionClosedError

    async with asyncio.timeout(10):
        reader = await _WS.connect(f"{front.url}/api/stations/{_ID}/feed/frames")
        reading = asyncio.create_task(first_frame(reader))
        while not reading.done():  # the reader connects through the server, so send until a frame arrives
            front.publisher.publish_frame("frames.camera.overview", frame, None)
            await asyncio.sleep(0.01)
        message = await reading
        await reader.close()

    ((topic, value),) = message.topics.items()
    assert topic == f"stations.{_ID}.frames.camera.overview"
    assert value is not None
    assert value.frame == frame
    assert value.state == front.publisher.state.snapshot().cursor


@pytest.mark.slow
async def test_a_command_reaches_the_service_and_its_answer_comes_back_unchanged(front: _Front) -> None:
    status, headers, content = await call(
        f"{front.url}/api/stations/{_ID}/sessions/abc/instrument/devices/t%2F1?dry=1",
        "PATCH",
        b'{"label": "x"}',
        {"If-Match": '"v0"'},
    )

    assert status == 202
    assert (headers["etag"], headers["vxl-feed-cursor"]) == ('"v1"', '"a:1"')
    assert json.loads(content) == {
        "method": "PATCH",
        "path": f"/api/stations/{_ID}/sessions/abc/instrument/devices/t%2F1",
        "query": "dry=1",
        "body": '{"label": "x"}',
        "if_match": '"v0"',
    }


@pytest.mark.slow
async def test_a_method_that_the_service_does_not_take_keeps_its_allow_header(front: _Front) -> None:
    status, headers, _ = await call(f"{front.url}/api/stations/{_ID}/sessions/abc", "DELETE", None, {})

    assert (status, headers["allow"]) == (405, "PATCH")


@pytest.mark.slow
async def test_a_service_that_does_not_answer_gives_a_502_problem(tmp_path: Path) -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    app = _app(tmp_path, f"http://127.0.0.1:{port}/api/stations/{_ID}")

    async with Listener(app) as listener:
        status, headers, content = await call(f"http://127.0.0.1:{listener.port}/api/stations/{_ID}/sessions", "POST")

    assert status == 502
    assert headers["content-type"] == "application/problem+json"
    assert json.loads(content)["status"] == 502
    assert json.loads(content)["errors"][0]["code"] == "uplink.station_offline"


async def _open(url: str) -> tuple[Connection, str | bytes]:
    """A feed connection at ``url`` and its first message, once the server takes readers: it closes them with
    :data:`FEED_CLOSED` while it has no feed."""
    while True:
        connection = await _WS.connect(url)
        try:
            return connection, await connection.receive()
        except ConnectionClosedError as closed:
            if closed.code != FEED_CLOSED:
                raise
            await asyncio.sleep(0.05)


async def _refusal(url: str) -> ConnectionClosedError:
    """How the feed at ``url`` closes a new reader at once."""
    return await until_closed(await _WS.connect(url))


@pytest.mark.slow
async def test_a_window_sees_the_station_go_offline_and_starts_over_when_it_is_back(tmp_path: Path) -> None:
    publisher = FeedPublisher(f"stations.{_ID}")
    publisher.publish({"station": {"id": _ID, "name": "bench 2"}})
    feed = Starlette(routes=publisher.routes(_WS, f"/api/stations/{_ID}"))

    async with asyncio.timeout(20), Listener(feed) as service:
        app = _app(tmp_path, f"http://127.0.0.1:{service.port}/api/stations/{_ID}")
        async with Listener(app) as listener:
            base = f"http://127.0.0.1:{listener.port}/api"
            window, _ = await _open(f"{base}/stations/{_ID}/feed/state")
            online = json.loads((await call(f"{base}/stations"))[2])
            await service.__aexit__(None, None, None)  # the service stops
            closed = await until_closed(window)
            refused = await _refusal(f"{base}/stations/{_ID}/feed/frames")
            answers = await call(base)
            offline = json.loads((await call(f"{base}/stations"))[2])
            publisher.replace({"status": "idle"})  # the service is back, with a new stream
            async with Listener(feed, port=service.port):
                window, data = await _open(f"{base}/stations/{_ID}/feed/state")
                await window.close()
    back = StateMessage.from_wire(data)

    assert closed.code == refused.code == FEED_CLOSED
    assert answers[0] == 200
    local = {
        "id": _SETTINGS.machine.id,
        "name": "bench 2",
        "host": "",
        "version": "",
        "last_seen_at": None,
        "status": None,
        "session": None,
        "activities": [],
        "instruments": [],
    }
    assert online == {"items": [{**local, "online": True}]}
    assert offline == {"items": [{**local, "online": False}]}
    assert (back.full, back.topics) == (True, {f"stations.{_ID}.status": "idle"})


@pytest.mark.parametrize("upstream", ["http://127.0.0.1:5600", "http://127.0.0.1:5600/stations/s"])
def test_an_upstream_that_is_no_path_under_api_is_refused(upstream: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no address of a station service"):
        _app(tmp_path, upstream)


@pytest.mark.slow
async def test_a_data_folder_that_does_not_exist_yet_answers_404(tmp_path: Path) -> None:
    app = _app(tmp_path, f"http://127.0.0.1:9/api/stations/{_ID}", data=tmp_path / "later")

    async with Listener(app) as listener:
        status, headers, _ = await call(f"http://127.0.0.1:{listener.port}/api/stations/{_ID}/data/image.bin")

    assert (status, headers["content-type"]) == (404, "application/problem+json")


def _acquisition(created_at: dt.datetime, instrument: str = "bench") -> Acquisition:
    return Acquisition(
        id=uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
        host="rig",
        created_at=created_at,
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": instrument},
        instrument_state={"metadata_schema": MetadataSchemaChoice.imaging().model_dump(mode="json")},
        visits=[Visit(task="a", profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}})],
    )


@pytest.mark.slow
async def test_the_history_gives_the_stored_acquisitions_and_log_lines(front: _Front) -> None:
    acquisition = _acquisition(dt.datetime.now(tz=dt.UTC))
    await front.db.write(front.db.acquisitions.save, acquisition)
    await front.db.write(front.db.logs.open_window, acquisition.id, await front.db.logs.last_stored())
    warm = NewLogEntry(dt.datetime.now(tz=dt.UTC), level=30, logger="tests.server", message="the laser is warm")
    line = await front.db.write(front.db.logs.add, warm)
    station = f"{front.url}/api/stations/{_ID}"

    listed = await call(f"{front.url}/api/acquisitions?station={_ID}")
    none = await call(f"{front.url}/api/acquisitions?station={_ID}&status=completed")
    url = f"{front.url}/api/acquisitions/{acquisition.id}"
    one = await call(url)
    same = await call(url, headers={"If-None-Match": one[1]["etag"]})
    missing = await call(f"{front.url}/api/acquisitions/{uuid4()}")
    run_log = await call(f"{url}/log")
    lines = await call(f"{station}/logs?after_seq={line.seq - 1}")
    refused = await call(f"{station}/logs?limit=0")

    answers = (listed, none, one, same, missing, lines, refused)
    assert [answer[0] for answer in answers] == [200, 200, 200, 304, 404, 200, 422]
    assert json.loads(listed[2]) == {
        "items": [
            {
                "id": str(acquisition.id),
                "revision": 1,
                "instrument": "bench",
                "instrument_name": None,
                "status": "preparing",
                "created_at": json.loads(listed[2])["items"][0]["created_at"],
                "name": None,
                "folder": "runs/1",
                "started_at": None,
                "ended_at": None,
                "operator": "ana",
                "operator_id": acquisition.operator.id,
                "tasks": ["a"],
                "visits": 1,
                "completed": 0,
                "station_id": _ID,
                "samples": [],
            }
        ],
        "next_cursor": None,
        "total": 1,
    }
    assert json.loads(none[2]) == {"items": [], "next_cursor": None, "total": 0}
    assert run_log[0] == 200
    assert json.loads(run_log[2])["items"] == [line.model_dump(mode="json")]
    assert json.loads(one[2]) == {
        "station_id": _ID,
        "acquisition": acquisition.model_dump(mode="json", by_alias=True),
        "report": acquisition.report().model_dump(mode="json"),
        "tasks": [task.model_dump(mode="json") for task in acquisition.tasks()],
        "instrument_name": None,
    }
    assert json.loads(lines[2]) == {
        "kind": "page",
        "table": "logs",
        "items": [line.model_dump(mode="json")],
        "next_after_seq": None,
    }


@pytest.mark.slow
async def test_volume_progress_keeps_the_list_revision_until_the_run_ends(front: _Front) -> None:
    now = dt.datetime.now(tz=dt.UTC)
    run = _acquisition(now).changed(started_at=now)
    records = f"stations.{_ID}.records"
    progress = f"stations.{_ID}.acquisition_progress"
    await front.db.write(front.db.acquisitions.save, run)
    async with asyncio.timeout(10), aclosing(state_messages(f"{front.url}/api")) as messages:
        changes = (m.topics async for m in messages if progress in m.topics)
        first = (await anext(changes))[records]
        assert isinstance(first, dict)
        visit = run.visits[0].model_copy(update={"started_at": now, "ended_at": now, "result": "completed"})
        run = run.changed(visits=[visit])
        await front.db.write(front.db.acquisitions.save, run)
        update = await anext(changes)
        assert update[progress] == {"id": str(run.id), "revision": run.revision, "completed": 1}
        current = update[records]
        assert isinstance(current, dict)
        assert current["acquisitions"] != first["acquisitions"]
        assert current["acquisition_list"] == first["acquisition_list"]
        await front.db.write(front.db.acquisitions.save, run.ended("completed", now))
        end = await anext(changes)
        assert end[progress] is None
        final = end[records]
        assert isinstance(final, dict)
        assert final["acquisition_list"] != first["acquisition_list"]


@pytest.mark.slow
async def test_the_acquisitions_come_in_pages_newest_first_and_by_instrument(front: _Front) -> None:
    start = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    made = [_acquisition(start + dt.timedelta(minutes=minute)) for minute in range(5)]
    other = _acquisition(start, instrument="other").changed(name="Cortex A", started_at=start)
    for acquisition in (*made, other):
        await front.db.write(front.db.acquisitions.save, acquisition)
    listing = f"{front.url}/api/acquisitions?station={_ID}&instrument=bench&limit=2"

    seen: list[str] = []
    cursor: str | None = ""
    while cursor is not None:
        page = json.loads((await call(f"{listing}&cursor={cursor}" if cursor else listing))[2])
        assert page["total"] == len(made)
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
    since = quote((start + dt.timedelta(minutes=3)).isoformat())
    late = json.loads((await call(f"{listing}&created_from={since}"))[2])
    both = json.loads((await call(f"{front.url}/api/acquisitions?station={_ID}&instrument=bench&instrument=other"))[2])

    assert seen == [str(acquisition.id) for acquisition in reversed(made)]
    assert len(both["items"]) == 6
    assert [item["id"] for item in late["items"]] == [str(made[4].id), str(made[3].id)]
    assert late["next_cursor"] is None

    url = f"{front.url}/api/acquisitions"
    found = json.loads((await call(f"{url}?q=ORTex&sample=none&started_to={since}"))[2])
    assert [item["id"] for item in found["items"]] == [str(other.id)]
    ascending = json.loads((await call(f"{listing}&desc=false&q=RUNS"))[2])
    assert ascending["total"] == len(made)
    assert [row["id"] for row in ascending["items"]] == [str(run.id) for run in made[:2]]
    stale = await call(f"{listing}&cursor={ascending['next_cursor']}")
    assert 400 <= stale[0] < 500
    assert (await call(f"{url}?sort=station"))[0] == 422


@pytest.mark.slow
async def test_sample_directory_pages_and_direct_links_leave_picker_reads_intact(front: _Front) -> None:
    url = f"{front.url}/api/samples"
    ids = []
    for name in ("Brain", "brain", "Slab"):
        body = json.dumps({"name": name, "parents": ids[:1] if name == "Slab" else []}).encode()
        status, _, content = await call(url, "POST", body, {"Content-Type": "application/json"})
        assert status == 201
        ids.append(json.loads(content)["id"])

    first = json.loads((await call(f"{url}/search?q=rai&limit=1"))[2])
    assert first["total"] == 2
    assert {"metadata", "sort_key", "parents"}.isdisjoint(first["items"][0])
    cursor = first["next_cursor"]
    second = json.loads((await call(f"{url}/search?q=rai&cursor={cursor}"))[2])
    assert second["total"] == 2
    assert second["next_cursor"] is None
    assert [s["id"] for s in first["items"] + second["items"]] == sorted(ids[:2])
    assert (await call(f"{url}/search?q=rai&sort=runs&cursor={cursor}"))[0] == 422
    assert (await call(f"{url}/search?cursor=invalid"))[0] == 422
    assert (await call(f"{url}/search?limit=0"))[0] == 422
    assert (await call(f"{url}/search?sort=unknown"))[0] == 422
    by_id = json.loads((await call(f"{url}/search?q={ids[-1]}"))[2])
    assert [s["name"] for s in by_id["items"]] == ["Slab"]
    filtered = json.loads((await call(f"{url}/search?parent={ids[1]}&parent={ids[0]}&has_runs=false"))[2])
    assert filtered == by_id
    detail = json.loads((await call(f"{url}/{ids[0]}"))[2])
    assert detail["children"][0]["id"] == ids[-1]
    assert detail["parents"] == []
    assert (await call(f"{url}/missing"))[0] == 404
    assert json.loads((await call(f"{url}/names?id={ids[0]}"))[2]) == {ids[0]: "Brain"}
    assert json.loads((await call(f"{url}?q=slab"))[2])[0]["parents"] == [ids[0]]


@pytest.mark.slow
async def test_runs_filter_by_id_and_keep_the_sample_name_recorded_at_start(front: _Front) -> None:
    now = dt.datetime.now(tz=dt.UTC)
    run = _acquisition(now)
    sample = {"id": _ID, "name": "At start"}
    run = run.changed(
        started_at=now,
        instrument_state={**run.instrument_state, "plan": [{"id": "a", "sample": sample}]},
        visits=[run.visits[0].model_copy(update={"started_at": now})],
    )
    await front.db.write(front.db.acquisitions.save, run)
    url = f"{front.url}/api"
    async with asyncio.timeout(10), aclosing(state_messages(url)) as messages:
        updates = (m.topics["hub.records"] async for m in messages if "hub.records" in m.topics)
        before = await anext(updates)
        assert isinstance(before, dict)
        body = json.dumps({**sample, "name": "Today"}).encode()
        assert (await call(f"{url}/samples", "POST", body, {"Content-Type": "application/json"}))[0] == 201
        after = await anext(u async for u in updates if isinstance(u, dict) and u["samples"] != before["samples"])
        assert after["people"] == before["people"]
    assert json.loads((await call(f"{url}/samples/names?id={_ID}"))[2]) == {_ID: "Today"}
    listed = json.loads((await call(f"{url}/acquisitions?sample={_ID}"))[2])
    assert listed["items"][0]["samples"] == [sample]
    assert "sample_names" not in listed


@pytest.mark.slow
async def test_the_web_app_is_served_and_its_own_routes_get_the_index_page(front: _Front) -> None:
    index = await call(f"{front.url}/")
    page = await call(f"{front.url}/stations/s/run")
    script = await call(f"{front.url}/app.js")
    schema = await call(f"{front.url}/openapi.json")
    no_data = await call(f"{front.url}/api/nothing")
    other = await call(f"{front.url}/api/stations/other/instruments")

    assert (index[0], page[0], script[0], no_data[0], other[0]) == (200, 200, 200, 404, 404)
    assert index[2] == page[2] == b"<html>the app</html>"
    assert script[2] == b"run()"
    assert json.loads(schema[2]) == api_schema()
    assert no_data[1]["content-type"] == "application/problem+json"


def test_the_hub_describes_station_routes_without_loading_the_instrument_runtime() -> None:
    code = """
import sys
from vxl_app.server.app import api_schema
schema = api_schema()
assert "/api/stations/{station_id}/sessions" in schema["paths"]
assert "/api/stations/{station_id}/sessions/{session_id}/instrument/commands/{name}" in schema["paths"]
print(*sorted(sys.modules))
"""
    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    runtime = {
        "vxl",
        "rigup",
        "vxl_spim",
        "vxl_drivers",
        "ome_zarr_writer",
        "vxl_app.station.station",
        "vxl_app.station.service",
        "vxl_app.station.acquisitions",
        "numpy",
    }
    assert not runtime.intersection(loaded)
