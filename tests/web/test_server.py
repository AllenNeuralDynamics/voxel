"""Tests for the server, from outside: a small service behind it, and readers and HTTP calls in front of it."""

import asyncio
import datetime as dt
import http.client
import json
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit
from uuid import uuid4

import pytest
from pydantic import JsonValue
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from vxl_core.acquisition import Acquisition, Image, Operator, Visit
from vxl_core.storage import StorageSpec
from vxlib.vector import Transform, Vec3D

from vxl.lab import LabRecords
from vxl.settings import LabSettings, StationSettings, VoxelSettings
from vxl.station.records import StationRecords
from vxl.web.feed import FEED_CLOSED, FeedFrame, FeedMessage, FeedPublisher, feed_routes, unpack_frames
from vxl.web.listener import Listener
from vxl.web.server import Server
from vxl.web.transport import Connection, ConnectionClosedError, WebSocketTransport

from .support import state_messages

_TRANSFORM = Transform(
    Vec3D(z=0.0, y=0.0, x=0.0),
    (Vec3D(z=1.0, y=0.0, x=0.0), Vec3D(z=0.0, y=1.0, x=0.0), Vec3D(z=0.0, y=0.0, x=1.0)),
    (2, 4, 4),
)


_WS = WebSocketTransport()
_ID = "a123456789abcdefghjkmnpqrs"
_SETTINGS = VoxelSettings(id=_ID, lab=LabSettings(), station=StationSettings(name="bench 2"))


def _server(stations: Path, station: str, *, data: Path | None = None, web: Path | None = None) -> Server:
    """A server that runs its own lab in ``stations``, in front of the station service at ``station``."""
    lab = LabRecords(stations / "lab.sqlite3")
    return Server(_SETTINGS, lab=lab, stations=stations, station=station, data=data, web=web)


@dataclass
class _Front:
    """A server in front of a small service: the service's publisher and records, and the server's address."""

    publisher: FeedPublisher
    records: StationRecords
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
        *feed_routes(publisher, _WS, f"/api/stations/{_ID}"),
        Route(f"/api/stations/{_ID}/{{path:path}}", _echo, methods=["PATCH"]),
    ]
    records = StationRecords(tmp_path / _ID / "records.sqlite3", resolve_root=lambda _spec: tmp_path / "store")
    (tmp_path / "store").mkdir()
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("<html>the app</html>")
    (tmp_path / "web" / "app.js").write_text("run()")
    async with Listener(Starlette(routes=routes)) as upstream:
        station = f"http://127.0.0.1:{upstream.port}/api/stations/{_ID}"
        server = _server(tmp_path, station, data=tmp_path / "store", web=tmp_path / "web")
        async with server, Listener(server.app) as listener:
            await (await _open(f"http://127.0.0.1:{listener.port}/api/stations/{_ID}/feed/state"))[0].close()
            yield _Front(publisher, records, f"http://127.0.0.1:{listener.port}")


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
    assert change.cursor == front.publisher.snapshot().cursor


@pytest.mark.slow
async def test_a_frame_passes_unopened_and_keeps_its_link_to_the_state(front: _Front) -> None:
    frame = bytes(range(256)) * 100

    async def first_frame(reader: Connection) -> FeedMessage[FeedFrame]:
        """The first message with a frame: the first message of a reader is full, and may have none."""
        async for packet in reader:
            if isinstance(packet, bytes) and (message := unpack_frames(packet)).topics:
                return message
        raise ConnectionClosedError

    async with asyncio.timeout(10):
        reader = await _WS.connect(f"{front.url}/api/stations/{_ID}/feed/frames")
        reading = asyncio.create_task(first_frame(reader))
        while not reading.done():  # the reader connects through the server, so send until a frame arrives
            front.publisher.publish_frame("instrument.frames.camera.overview", frame, None)
            await asyncio.sleep(0.01)
        message = await reading
        await reader.close()

    ((topic, value),) = message.topics.items()
    assert topic == f"stations.{_ID}.instrument.frames.camera.overview"
    assert value is not None
    assert value.frame == frame
    assert value.state == front.publisher.snapshot().cursor


@pytest.mark.slow
async def test_a_command_reaches_the_service_and_its_answer_comes_back_unchanged(front: _Front) -> None:
    status, headers, content = await call(
        f"{front.url}/api/stations/{_ID}/instrument/state/plan/t%2F1?dry=1",
        "PATCH",
        b'{"label": "x"}',
        {"If-Match": '"v0"'},
    )

    assert status == 202
    assert (headers["etag"], headers["vxl-feed-cursor"]) == ('"v1"', '"a:1"')
    assert json.loads(content) == {
        "method": "PATCH",
        "path": f"/api/stations/{_ID}/instrument/state/plan/t%2F1",
        "query": "dry=1",
        "body": '{"label": "x"}',
        "if_match": '"v0"',
    }


@pytest.mark.slow
async def test_a_method_that_the_service_does_not_take_keeps_its_allow_header(front: _Front) -> None:
    status, headers, _ = await call(f"{front.url}/api/stations/{_ID}/instrument/state/plan/t1", "DELETE", None, {})

    assert (status, headers["allow"]) == (405, "PATCH")


@pytest.mark.slow
async def test_a_service_that_does_not_answer_gives_a_502_problem(tmp_path: Path) -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    server = _server(tmp_path, f"http://127.0.0.1:{port}/api/stations/{_ID}")

    async with server, Listener(server.app) as listener:
        status, headers, content = await call(
            f"http://127.0.0.1:{listener.port}/api/stations/{_ID}/session:open", "POST"
        )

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
    return await _until_closed(await _WS.connect(url))


async def _until_closed(connection: Connection) -> ConnectionClosedError:
    """How ``connection`` closes, after the messages that come before."""
    while True:
        try:
            await connection.receive()
        except ConnectionClosedError as closed:
            return closed


@pytest.mark.slow
async def test_a_window_sees_the_station_go_offline_and_starts_over_when_it_is_back(tmp_path: Path) -> None:
    publisher = FeedPublisher(f"stations.{_ID}")
    publisher.publish({"station": {"id": _ID, "name": "bench 2"}})
    feed = Starlette(routes=feed_routes(publisher, _WS, f"/api/stations/{_ID}"))

    async with asyncio.timeout(20), Listener(feed) as service:
        server = _server(tmp_path, f"http://127.0.0.1:{service.port}/api/stations/{_ID}")
        async with server, Listener(server.app) as listener:
            base = f"http://127.0.0.1:{listener.port}/api"
            window, _ = await _open(f"{base}/stations/{_ID}/feed/state")
            online = json.loads((await call(f"{base}/stations"))[2])
            await service.__aexit__(None, None, None)  # the service stops
            closed = await _until_closed(window)
            refused = await _refusal(f"{base}/stations/{_ID}/feed/frames")
            answers = await call(base)
            offline = json.loads((await call(f"{base}/stations"))[2])
            publisher.replace({"status": "idle"})  # the service is back, with a new stream
            async with Listener(feed, port=service.port):
                window, data = await _open(f"{base}/stations/{_ID}/feed/state")
                await window.close()
    back = FeedMessage[JsonValue].model_validate_json(data)

    assert closed.code == refused.code == FEED_CLOSED
    assert answers[0] == 200
    assert online == {"items": [{"id": _ID, "name": "bench 2", "online": True}]}
    assert offline == {"items": [{"id": _ID, "name": "bench 2", "online": False}]}
    assert (back.full, back.topics) == (True, {f"stations.{_ID}.status": "idle"})


@pytest.mark.parametrize("upstream", ["http://127.0.0.1:5600", "http://127.0.0.1:5600/stations/s"])
def test_an_upstream_that_is_no_path_under_api_is_refused(upstream: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no address of a station service"):
        _server(tmp_path, upstream)


@pytest.mark.slow
async def test_a_data_folder_that_does_not_exist_yet_answers_404(tmp_path: Path) -> None:
    server = _server(tmp_path, f"http://127.0.0.1:9/api/stations/{_ID}", data=tmp_path / "later")

    async with server, Listener(server.app) as listener:
        status, headers, _ = await call(f"http://127.0.0.1:{listener.port}/api/stations/{_ID}/data/image.bin")

    assert (status, headers["content-type"]) == (404, "application/problem+json")


def _acquisition(created_at: dt.datetime, instrument: str = "bench") -> Acquisition:
    return Acquisition(
        id=uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
        host="rig",
        created_at=created_at,
        storage=StorageSpec(),
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": instrument},
        instrument_state={},
        visits=[Visit(task="a", profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}})],
    )


@pytest.mark.slow
async def test_the_history_gives_the_stored_acquisitions_and_log_lines(front: _Front) -> None:
    acquisition = _acquisition(dt.datetime.now(tz=dt.UTC))
    await front.records.acquisitions.save(acquisition, write_file=False)
    line = await front.records.logs.append(
        emitted_at=dt.datetime.now(tz=dt.UTC), level=30, logger="tests.server", message="the laser is warm"
    )
    station = f"{front.url}/api/stations/{_ID}"

    listed = await call(f"{station}/acquisitions")
    none = await call(f"{station}/acquisitions?status=completed")
    one = await call(f"{station}/acquisitions/{acquisition.id}")
    same = await call(f"{station}/acquisitions/{acquisition.id}", headers={"If-None-Match": one[1]["etag"]})
    missing = await call(f"{station}/acquisitions/{uuid4()}")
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
                "status": "preparing",
                "created_at": json.loads(listed[2])["items"][0]["created_at"],
                "operator": "ana",
                "tasks": ["a"],
                "visits": 1,
                "completed": 0,
            }
        ],
        "next_cursor": None,
    }
    assert json.loads(none[2]) == {"items": [], "next_cursor": None}
    assert json.loads(one[2]) == acquisition.for_readers()
    assert json.loads(lines[2]) == {
        "kind": "page",
        "table": "logs",
        "items": [line.model_dump(mode="json")],
        "next_after_seq": None,
    }


@pytest.mark.slow
async def test_the_acquisitions_come_in_pages_newest_first_and_by_instrument(front: _Front) -> None:
    start = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    made = [_acquisition(start + dt.timedelta(minutes=minute)) for minute in range(5)]
    other = _acquisition(start, instrument="other")
    for acquisition in (*made, other):
        await front.records.acquisitions.save(acquisition, write_file=False)
    listing = f"{front.url}/api/stations/{_ID}/acquisitions?instrument=bench&limit=2"

    seen: list[str] = []
    cursor: str | None = ""
    while cursor is not None:
        page = json.loads((await call(f"{listing}&cursor={cursor}" if cursor else listing))[2])
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
    since = quote((start + dt.timedelta(minutes=3)).isoformat())
    late = json.loads((await call(f"{listing}&created_from={since}"))[2])

    assert seen == [str(acquisition.id) for acquisition in reversed(made)]
    assert [item["id"] for item in late["items"]] == [str(made[4].id), str(made[3].id)]
    assert late["next_cursor"] is None


@pytest.mark.slow
async def test_the_web_app_is_served_and_its_own_routes_get_the_index_page(front: _Front) -> None:
    index = await call(f"{front.url}/")
    page = await call(f"{front.url}/stations/s/run")
    script = await call(f"{front.url}/app.js")
    no_data = await call(f"{front.url}/api/nothing")
    other = await call(f"{front.url}/api/stations/other/instruments")

    assert (index[0], page[0], script[0], no_data[0], other[0]) == (200, 200, 200, 404, 404)
    assert index[2] == page[2] == b"<html>the app</html>"
    assert script[2] == b"run()"
    assert no_data[1]["content-type"] == "application/problem+json"


@pytest.mark.slow
def test_the_server_loads_no_instrument_and_no_device_driver() -> None:
    code = "import sys, vxl.web.server; print(*sorted(sys.modules))"

    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()

    assert "vxl.web.server" in loaded
    instrument = (
        "vxl_core.instrument",
        "vxl.station.station",
        "vxl.web.station",
        "vxl_core.devices.",
        "vxl_spim",
        "vxl_drivers",
    )
    assert [name for name in loaded if name.startswith(instrument) and name != "vxl_core.devices.base"] == []
