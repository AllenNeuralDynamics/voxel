"""The server: the web front of 1 service on the same computer, and the ``vxl-server`` program that runs it. It
carries what the service owns, and owns no state.

It imports the shared parts of :mod:`vxl.web` (feed, listener, problems, transport), and nothing else of ``vxl``, so
that a server in another language can take its place.

The routes that a window uses for 1 station are the same on every server (:class:`StationRoutes`). Only what they
talk to, the station's :class:`Upstream`, differs: here the station service on the same computer.
"""

import argparse
import asyncio
import datetime as dt
import http.client
import json
import logging
import os
import signal
import sqlite3
import stat
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http import HTTPStatus
from ipaddress import IPv4Address
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Protocol, Self
from urllib.parse import quote, urlsplit

from pydantic import JsonValue
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import Receive, Scope, Send
from vxlib.schema import FrozenModel

from vxl.web.feed import FeedCursor, FeedRelay, feed_routes, keep_reading
from vxl.web.listener import Listener
from vxl.web.problems import ProblemDetails
from vxl.web.transport import Transport, WebSocketTransport

logger = logging.getLogger(__name__)

_API = "/api"
"""Every path of a service is under it. The other paths belong to the web app."""

_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]

_OF_1_CONNECTION = frozenset(
    {
        "connection",
        "content-length",
        "host",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)
"""The headers that describe 1 connection, not the call: they are not passed on."""

OPERATOR_HEADER = "Vxl-Operator"
"""The header that names who asked for an operation: an operator id, with the name percent-encoded after its prefix. A
window sends only its name. This server passes it on as ``local:<name>``, so a window can never claim a ``lab:`` id.
The station service takes a call without it as from the computer's user."""

_OF_THIS_SERVER = frozenset({"date", "server"})
"""The headers that this server writes into each answer by itself."""

_TIMEOUT_S = 120.0

_CALLS_AT_ONCE = 32
"""How many calls wait for the service at once: more than the default thread pool, which the history also uses."""

STATION_OFFLINE = "tag:voxel,2026:station-offline"
"""The problem type of a ``502``: the station does not answer, for any cause. The detail gives the cause."""

_MAX_ROWS = 1000

_MAX_SEQ = 2**62
"""Above every place in the log that the database can hold."""

_LIST = (
    "SELECT id, revision, instrument, status, created_at_us, summary_json FROM acquisitions "
    "WHERE archived_at_us IS NULL AND created_at_us >= ? AND created_at_us < ? AND (created_at_us, id) < (?, ?)"
)
_NEWEST_FIRST = " ORDER BY created_at_us DESC, id DESC LIMIT ?"
_ACQUISITIONS: dict[tuple[str, ...], str] = {
    (): _LIST + _NEWEST_FIRST,
    ("status",): _LIST + " AND status = ?" + _NEWEST_FIRST,
    ("instrument",): _LIST + " AND instrument = ?" + _NEWEST_FIRST,
    ("status", "instrument"): _LIST + " AND status = ? AND instrument = ?" + _NEWEST_FIRST,
}
"""The list of acquisitions, by the filters asked for. Each is a fixed query, so each uses the index of its filters."""


class History:
    """Reads the ``records.sqlite3`` of a station, read-only, and answers as JSON under ``prefix``: its acquisitions
    and its log. Each query opens its own connection in a thread, and at most ``at_once`` run together, so a slow
    query delays only other queries. A list answers ``items`` and where the next page starts, ``null`` at the end.
    A log line has the form of the feed's ``log`` topic."""

    def __init__(self, path: Path, *, at_once: int = 4) -> None:
        self._path = path.resolve()
        self._slots = asyncio.Semaphore(at_once)

    def routes(self, prefix: str = "") -> list[Route]:
        """The routes of the acquisitions and the log, under ``prefix``."""
        return [
            Route(f"{prefix}/acquisitions", self._acquisitions),
            Route(f"{prefix}/acquisitions/{{acquisition_id}}", self._acquisition),
            Route(f"{prefix}/acquisitions/{{acquisition_id}}/log", self._acquisition_log),
            Route(f"{prefix}/logs", self._logs),
        ]

    async def _acquisitions(self, request: Request) -> Response:
        """The acquisitions that are not archived, newest first, 1 page of ``limit``. ``status``, ``instrument``,
        ``created_from`` and ``created_to`` (ISO 8601) filter them; ``cursor`` is the ``next_cursor`` of the page
        before. Each item has what the record's summary holds."""
        asked = request.query_params
        try:
            limit = self._limit(request, 50)
            created, _, last = asked.get("cursor", f"{_MAX_SEQ}:").partition(":")
            window = (
                self._micros(asked["created_from"]) if "created_from" in asked else 0,
                self._micros(asked["created_to"]) if "created_to" in asked else _MAX_SEQ,
                int(created),
                last,
            )
        except ValueError as error:
            return ProblemDetails.response(422, str(error), request.url.path)
        filters = tuple(name for name in ("status", "instrument") if name in asked)
        query, values = _ACQUISITIONS[filters], (*window, *(asked[name] for name in filters))

        def read(connection: sqlite3.Connection) -> dict[str, Any]:
            rows = connection.execute(query, (*values, limit + 1)).fetchall()
            more, rows = len(rows) > limit, rows[:limit]
            return {
                "items": [
                    {
                        **self.loaded(row["summary_json"]),
                        "id": row["id"],
                        "revision": row["revision"],
                        "instrument": row["instrument"],
                        "status": row["status"],
                        "created_at": self.time(row["created_at_us"]),
                    }
                    for row in rows
                ],
                "next_cursor": f"{rows[-1]['created_at_us']}:{rows[-1]['id']}" if more else None,
            }

        return await self._answer(request, read)

    async def _acquisition(self, request: Request) -> Response:
        """The record of 1 acquisition as stored, with its statuses. Its revision is its tag: a request with that tag
        in ``If-None-Match`` answers ``304``."""

        def read(connection: sqlite3.Connection) -> Response | None:
            row = connection.execute(
                "SELECT acquisition_json, revision FROM acquisitions WHERE id = ? AND archived_at_us IS NULL",
                (request.path_params["acquisition_id"],),
            ).fetchone()
            if row is None:
                return None
            tag = f'"{row["revision"]}"'
            if request.headers.get("if-none-match") == tag:
                return Response(status_code=304, headers={"ETag": tag})
            return JSONResponse(self.loaded(row["acquisition_json"]), headers={"ETag": tag})

        return await self._answer(request, read)

    async def _acquisition_log(self, request: Request) -> Response:
        """The log lines of 1 acquisition, after ``after_seq``, in order, 1 page of ``limit``."""
        try:
            after, limit = self._after(request), self._limit(request, _MAX_ROWS)
        except ValueError as error:
            return ProblemDetails.response(422, str(error), request.url.path)

        def read(connection: sqlite3.Connection) -> dict[str, Any] | None:
            window = connection.execute(
                "SELECT log_start_seq, log_end_seq FROM acquisitions WHERE id = ? AND archived_at_us IS NULL",
                (request.path_params["acquisition_id"],),
            ).fetchone()
            if window is None:
                return None
            if window["log_start_seq"] is None:
                return {"items": [], "next_after_seq": None}
            through = window["log_end_seq"] if window["log_end_seq"] is not None else _MAX_SEQ
            return self.lines(connection, max(after, window["log_start_seq"]), through, limit)

        return await self._answer(request, read)

    async def _logs(self, request: Request) -> Response:
        """The station's log lines after ``after_seq``, in order: what a reader of the ``log`` topic missed."""
        try:
            after, limit = self._after(request), self._limit(request, _MAX_ROWS)
        except ValueError as error:
            return ProblemDetails.response(422, str(error), request.url.path)
        return await self._answer(request, lambda connection: self.lines(connection, after, _MAX_SEQ, limit))

    async def _answer(self, request: Request, read: Callable[[sqlite3.Connection], Any]) -> Response:
        """The result of ``read``, as JSON unless it is an answer already; ``404`` when it finds nothing, ``503`` when
        the database cannot be read."""
        async with self._slots:
            try:
                found = await asyncio.to_thread(self._query, read)
            except sqlite3.Error as error:
                return ProblemDetails.response(503, f"the records cannot be read: {error}", request.url.path)
        if found is None:
            return ProblemDetails.response(404, "no such acquisition", request.url.path)
        return found if isinstance(found, Response) else JSONResponse(found)

    def _query(self, read: Callable[[sqlite3.Connection], Any]) -> Any:
        connection = sqlite3.connect(f"{self._path.as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            return read(connection)
        finally:
            connection.close()

    @classmethod
    def lines(cls, connection: sqlite3.Connection, after: int, through: int, limit: int) -> dict[str, Any]:
        """A page of log lines, and the ``after_seq`` of the next page; ``None`` once no line is left."""
        rows = connection.execute(
            "SELECT seq, emitted_at_us, recorded_at_us, level, logger, message, node_id, attributes_json, "
            "exception_json FROM logs WHERE seq > ? AND seq <= ? ORDER BY seq LIMIT ?",
            (after, through, limit + 1),
        ).fetchall()
        more, rows = len(rows) > limit, rows[:limit]
        items = [
            {
                "seq": row["seq"],
                "emitted_at": cls.time(row["emitted_at_us"]),
                "recorded_at": cls.time(row["recorded_at_us"]),
                "level": row["level"],
                "logger": row["logger"],
                "message": row["message"],
                "node_id": row["node_id"],
                "attributes": cls.loaded(row["attributes_json"]),
                "exception": None if row["exception_json"] is None else cls.loaded(row["exception_json"]),
            }
            for row in rows
        ]
        return {"items": items, "next_after_seq": items[-1]["seq"] if more else None}

    @staticmethod
    def loaded(text: str) -> Any:
        """Stored JSON, with ``None`` for each number that JSON cannot hold (NaN or an infinity)."""
        return json.loads(text, parse_constant=lambda _: None)

    @staticmethod
    def time(micros: int) -> str:
        """A stored time as ISO 8601 in UTC, as the feed writes times."""
        moment = dt.datetime.fromtimestamp(micros / 1_000_000, tz=dt.UTC)
        return moment.isoformat().replace("+00:00", "Z")

    @staticmethod
    def _micros(text: str) -> int:
        moment = dt.datetime.fromisoformat(text)
        if moment.tzinfo is None:
            raise ValueError(f"'{text}' has no time zone")
        return int(moment.timestamp() * 1_000_000)

    @staticmethod
    def _after(request: Request) -> int:
        after = int(request.query_params.get("after_seq", "0"))
        if not 0 <= after <= _MAX_SEQ:
            raise ValueError(f"after_seq must be between 0 and {_MAX_SEQ}")
        return after

    @staticmethod
    def _limit(request: Request, default: int) -> int:
        limit = int(request.query_params.get("limit", str(default)))
        if not 1 <= limit <= _MAX_ROWS:
            raise ValueError(f"limit must be between 1 and {_MAX_ROWS}")
        return limit


type RecordTable = Literal["operations", "acquisitions", "logs"]
"""The tables that the lab copies from a station."""

PAGE_BYTES = 256 * 1024
"""About the most that 1 page of records holds, so a page never holds up a message behind it for long."""


class Page(FrozenModel):
    """1 page of a table of records, in the order of its counter. ``more`` tells whether rows are left after it."""

    kind: Literal["page"] = "page"
    table: RecordTable
    items: list[JsonValue]
    more: bool


class RecordPages:
    """Reads the ``records.sqlite3`` of a station, read-only, in pages that the lab copies: each table in the order
    of its counter. Operations and acquisitions go by ``change_seq``, which goes up again when a row changes, and log
    lines by ``seq``, since they never change. A page holds at most ``limit`` rows and about :data:`PAGE_BYTES`, but
    always 1 row when 1 is left."""

    def __init__(self, path: Path) -> None:
        self._path = path.resolve()

    def page(self, table: RecordTable, after: int, limit: int) -> Page:
        """The rows of ``table`` after the counter ``after``."""
        connection = self._connect()
        try:
            rows = self._rows(connection, table, after, limit + 1)
        finally:
            connection.close()
        items: list[JsonValue] = []
        size = 0
        for row in rows[:limit]:
            size += len(json.dumps(row))
            if items and size > PAGE_BYTES:
                break
            items.append(row)
        return Page(table=table, items=items, more=len(rows) > len(items))

    def cursors(self) -> dict[RecordTable, FeedCursor]:
        """Where each table is now. The stream of each is this database's id, so a new database starts again."""
        connection = self._connect()
        try:
            database_id = str(connection.execute("SELECT database_id FROM identity").fetchone()[0])
            last = connection.execute(
                "SELECT (SELECT coalesce(max(change_seq), 0) FROM operations), "
                "(SELECT coalesce(max(change_seq), 0) FROM acquisitions), (SELECT coalesce(max(seq), 0) FROM logs)"
            ).fetchone()
        finally:
            connection.close()
        tables: tuple[RecordTable, ...] = ("operations", "acquisitions", "logs")
        return {table: FeedCursor(stream_id=database_id, seq=int(seq)) for table, seq in zip(tables, last, strict=True)}

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"{self._path.as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _rows(connection: sqlite3.Connection, table: RecordTable, after: int, limit: int) -> list[dict[str, JsonValue]]:
        if table == "logs":
            return History.lines(connection, after, _MAX_SEQ, limit)["items"]
        if table == "acquisitions":
            found = connection.execute(
                "SELECT id, change_seq, archived_at_us, acquisition_json FROM acquisitions "
                "WHERE change_seq > ? ORDER BY change_seq LIMIT ?",
                (after, limit),
            ).fetchall()
            return [
                {
                    "id": row["id"],
                    "change_seq": row["change_seq"],
                    "archived_at": None if row["archived_at_us"] is None else History.time(row["archived_at_us"]),
                    "acquisition": History.loaded(row["acquisition_json"]),
                }
                for row in found
            ]
        found = connection.execute(
            "SELECT * FROM operations WHERE change_seq > ? ORDER BY change_seq LIMIT ?", (after, limit)
        ).fetchall()
        return [
            {
                "seq": row["seq"],
                "change_seq": row["change_seq"],
                "operator": row["operator"],
                "method": row["method"],
                "path": row["path"],
                "body": None if row["body_json"] is None else History.loaded(row["body_json"]),
                "started_at": History.time(row["started_at_us"]),
                "ended_at": None if row["ended_at_us"] is None else History.time(row["ended_at_us"]),
                "status": row["status"],
                "result": None if row["result_json"] is None else History.loaded(row["result_json"]),
            }
            for row in found
        ]


class _Files(StaticFiles):
    """The files of a folder, read-only. While the folder does not exist, every path answers ``404``."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        await super().__call__(scope, receive, send)

    async def check_config(self) -> None:
        """Accept a folder that does not exist yet, such as a store before the first acquisition."""


class _AppFiles(_Files):
    """The files of a single-page web app: a path that is no file gets ``index.html``, so that the app's own routes
    load."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != HTTPStatus.NOT_FOUND:
                raise
            return await super().get_response("index.html", scope)


@dataclass(frozen=True)
class OperationRequest:
    """1 request of a window for its station, as the server got it, without the headers of 1 connection."""

    method: str
    target: str
    """The path and query, as sent."""
    headers: list[tuple[str, str]]
    body: bytes


@dataclass(frozen=True)
class OperationResponse:
    """The station's answer to an :class:`OperationRequest`."""

    status: int
    headers: list[tuple[str, str]]
    body: bytes


class Upstream(Protocol):
    """What the window routes of 1 station talk to. Each server gives 1 upstream per station."""

    relay: FeedRelay
    """The upstream fills it; windows read it."""
    history: "History | None"
    """The records; ``None`` when this server has none."""
    files: Path | None
    """The image files; ``None`` when they are not on this server."""

    async def request(self, operation: OperationRequest) -> OperationResponse:
        """The station's answer. Raises :class:`OSError` when the station does not answer."""
        ...


class ServiceUpstream:
    """The station service at ``url``, such as ``http://127.0.0.1:5600/api/stations/<id>``, on the same computer.
    From ``async with`` until its end it reads the service's feed into :attr:`relay`, 1 connection at a time. Until
    the first full message arrives, and again from the moment that connection ends, the relay is closed: it refuses
    readers and ends the open ones. The feed is read again after a wait that doubles from 0.5 s to 5 s."""

    def __init__(
        self, url: str, *, records: Path | None = None, data: Path | None = None, transport: Transport | None = None
    ) -> None:
        self._url = url.rstrip("/")
        self._service = urlsplit(url).netloc
        self._transport = transport or WebSocketTransport()
        self.relay = FeedRelay()
        self.history = History(records) if records is not None else None
        self.files = data
        self._tasks: list[asyncio.Task[None]] = []
        self._calls = ThreadPoolExecutor(max_workers=_CALLS_AT_ONCE, thread_name_prefix="vxl-server-call")

    async def __aenter__(self) -> Self:
        state, frames = f"{self._url}/feed/state", f"{self._url}/feed/frames"
        self._tasks = [
            asyncio.create_task(keep_reading(self._transport, state, self.relay.read_from, lost=self._lost)),
            asyncio.create_task(keep_reading(self._transport, frames, self.relay.read_frames_from)),
        ]
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self.relay.close()
        self._calls.shutdown(wait=False, cancel_futures=True)

    async def request(self, operation: OperationRequest) -> OperationResponse:
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(self._calls, self._send, operation)
        except http.client.HTTPException as error:
            raise ConnectionError(repr(error)) from error

    def _lost(self, reason: str) -> None:
        """The state feed of the service ended: close the windows' feeds until it is back."""
        if not self.relay.closed:
            logger.warning("Lost the feed of the service (%s); the windows wait for it", reason)
        self.relay.close()

    def _send(self, operation: OperationRequest) -> OperationResponse:
        connection = http.client.HTTPConnection(self._service, timeout=_TIMEOUT_S)
        try:
            connection.putrequest(operation.method, operation.target, skip_accept_encoding=True)
            for name, value in operation.headers:
                connection.putheader(name, value)
            if operation.body or operation.method in ("POST", "PUT", "PATCH"):
                connection.putheader("Content-Length", str(len(operation.body)))
            connection.endheaders(operation.body or None)
            answer = connection.getresponse()
            return OperationResponse(answer.status, answer.getheaders(), answer.read())
        finally:
            connection.close()


class StationRoutes:
    """The routes every window uses for 1 station, on any server, with ``upstream`` behind them. Under ``prefix``:

    - ``/feed/state`` and ``/feed/frames``: the upstream's relay;
    - ``/acquisitions/...`` and ``/logs``: its history, when it has one;
    - ``/data/...``: its files, read-only, when it has them;
    - any other path: an operation, passed to the upstream with the headers of the call, ``Vxl-Operator`` among
      them. When the station does not answer, the answer is a ``502`` problem of type :data:`STATION_OFFLINE`."""

    def __init__(self, upstream: Upstream, transport: Transport | None = None) -> None:
        self._upstream = upstream
        self._transport = transport or WebSocketTransport()

    def routes(self, prefix: str) -> list[BaseRoute]:
        upstream = self._upstream
        routes = feed_routes(upstream.relay, self._transport, prefix)
        if upstream.history is not None:
            routes += upstream.history.routes(prefix)
        if upstream.files is not None:
            routes.append(Mount(f"{prefix}/data", _Files(directory=upstream.files, check_dir=False)))
        routes.append(Route(f"{prefix}/{{path:path}}", self._pass_on, methods=_METHODS))
        return routes

    def listed(self, station_id: str) -> dict[str, Any]:
        """The station as ``GET /api/stations`` lists it. Its name comes from its feed, and is its id until the feed
        first gives one."""
        info = self._upstream.relay.snapshot().topics.get(f"stations.{station_id}.station")
        name = info.get("name") if isinstance(info, dict) else None
        return {"id": station_id, "name": name or station_id, "online": not self._upstream.relay.closed}

    async def _pass_on(self, request: Request) -> Response:
        """Pass ``request`` on to the upstream and give back the station's answer."""
        scope = request.scope
        target = (scope.get("raw_path") or quote(scope["path"]).encode()).decode("latin-1")
        if scope["query_string"]:
            target += "?" + scope["query_string"].decode("latin-1")
        headers = [
            (name.decode("latin-1"), value.decode("latin-1"))
            for name, value in request.headers.raw
            if name.decode("latin-1").lower() not in _OF_1_CONNECTION
            and name.decode("latin-1").lower() != OPERATOR_HEADER.lower()
        ]
        if name := request.headers.get(OPERATOR_HEADER, "").strip():
            headers.append((OPERATOR_HEADER, f"local:{name}"))
        operation = OperationRequest(request.method, target, headers, await request.body())
        try:
            answer = await self._upstream.request(operation)
        except OSError as error:
            detail = f"the station does not answer: {error!r}"
            return ProblemDetails.response(502, detail, request.url.path, problem_type=STATION_OFFLINE)
        response = Response(answer.body, status_code=answer.status)
        kept = [
            (name.lower().encode("latin-1"), value.encode("latin-1"))
            for name, value in answer.headers
            if name.lower() not in _OF_1_CONNECTION and name.lower() not in _OF_THIS_SERVER
        ]
        length = next((value for name, value in answer.headers if name.lower() == "content-length"), None)
        if request.method == "HEAD" and length is not None:
            kept.append((b"content-length", length.encode("latin-1")))
        elif answer.status not in (HTTPStatus.NO_CONTENT, HTTPStatus.NOT_MODIFIED):
            kept.append((b"content-length", str(len(answer.body)).encode()))
        response.raw_headers = kept
        return response


class Server:
    """The station's server: fronts the station service at ``upstream``, such as
    ``http://127.0.0.1:5600/api/stations/<id>``, from ``async with`` until its end. :attr:`app` serves:

    - ``GET /api``: an empty answer, also while the service does not answer: the server is there;
    - ``GET /api/stations``: the 1 station, as ``{"items": [{"id": ..., "name": ..., "online": true}]}``;
    - under the service's path: the :class:`StationRoutes`, with ``records`` and ``data`` when given;
    - any other path under ``/api``: not found;
    - every path outside ``/api``: the web app in ``web``, when given, so that its pages can have addresses such as
      ``/stations/<id>/run``."""

    def __init__(
        self, upstream: str, *, records: Path | None = None, data: Path | None = None, web: Path | None = None
    ) -> None:
        prefix = urlsplit(upstream).path.rstrip("/")
        if not prefix.startswith(f"{_API}/stations/"):
            raise ValueError(f"'{upstream}' is no address of a station service: its path is {_API}/stations/<id>")
        self._station_id = prefix.rsplit("/", 1)[1]
        self._upstream = ServiceUpstream(upstream, records=records, data=data)
        self._routes = StationRoutes(self._upstream)
        routes: list[BaseRoute] = [
            Route(_API, self._answers),
            Route(f"{_API}/stations", self._stations),
            *self._routes.routes(prefix),
            Route(f"{_API}/{{path:path}}", self._not_here, methods=_METHODS),
        ]
        if web is not None:
            routes.append(Mount("/", _AppFiles(directory=web, html=True, check_dir=False)))
        self.app = Starlette(routes=routes)
        ProblemDetails.install(self.app)

    async def __aenter__(self) -> Self:
        await self._upstream.__aenter__()
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        await self._upstream.__aexit__(kind, error, trace)

    async def _answers(self, _: Request) -> JSONResponse:
        return JSONResponse({})

    async def _stations(self, _: Request) -> JSONResponse:
        return JSONResponse({"items": [self._routes.listed(self._station_id)]})

    async def _not_here(self, _: Request) -> Response:
        raise HTTPException(HTTPStatus.NOT_FOUND, f"this server has station {self._station_id} only")


class ServerProgram:
    """1 run of ``vxl-server``, from its command-line arguments. The flags are the same for every server program,
    so that ``vxl`` can start another one in its place."""

    def __init__(self, argv: Sequence[str] | None = None) -> None:
        parser = argparse.ArgumentParser(prog="vxl-server", description="The web front of 1 Voxel service")
        parser.add_argument("--upstream", required=True, help="the service's local address, with its path")
        parser.add_argument("--port", type=int, default=8000, help="the port that windows open")
        parser.add_argument("--host", default=str(IPv4Address(0)), help="the address to listen on (default: all)")
        parser.add_argument("--records", type=Path, help="the service's records database")
        parser.add_argument("--data", type=Path, help="the folder of image files to serve under /data")
        parser.add_argument("--web", type=Path, help="the folder of the built web app")
        self._args = parser.parse_args(argv)

    async def run(self) -> None:
        """Serve until the program is stopped."""
        args = self._args
        server = Server(args.upstream, records=args.records, data=args.data, web=args.web)
        async with server, Listener(server.app, host=args.host, port=args.port):
            await asyncio.Event().wait()


def end_with_parent() -> None:
    """Stop (SIGTERM) when the program that started this one ends, also when it is killed: ``vxl start`` gives each
    server a pipe (or a socket) as stdin, which closes then. Every server program does this, as it takes the same
    flags. A copy of :func:`vxl.system.end_with_parent`: this file imports nothing of vxl but the web files."""
    try:
        mode = os.fstat(0).st_mode
    except OSError:  # no stdin at all
        return
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):  # a terminal, or /dev/null under a service manager
        return

    def wait() -> None:
        while os.read(0, 4096):  # b"" when the pipe closes
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=wait, name="end-with-parent", daemon=True).start()


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    end_with_parent()
    try:
        asyncio.run(ServerProgram(argv).run())
    except KeyboardInterrupt:
        return


__all__ = [
    "STATION_OFFLINE",
    "History",
    "OperationRequest",
    "OperationResponse",
    "Server",
    "ServerProgram",
    "ServiceUpstream",
    "StationRoutes",
    "Upstream",
    "main",
]

if __name__ == "__main__":
    main()
