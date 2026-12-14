"""The server: the 1 web front of a computer, and the ``vxl-server`` program that runs it
(``python -m vxl.web.server``). ``voxel.yaml`` turns its parts on:

- the station of this computer, reached directly (:class:`ServiceUpstream`), with what it uses of its lab
  (:class:`~vxl.web.lab.LabGateway`);
- the lab of this computer (:class:`~vxl.web.lab.LabRoutes`), with the stations of other computers through their
  uplinks (:class:`UplinkUpstream`). Other computers reach it only when the server listens on the lab network
  (``--host``);
- or the uplink of this computer's station to its lab on another computer (:class:`Uplink`).

Windows see the same routes for every station, under ``/api/stations/<id>``, and the lab's under ``/api/lab``."""

import argparse
import asyncio
import http.client
import itertools
import logging
import os
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http import HTTPStatus
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, Self, cast
from urllib.parse import quote, urlsplit

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Mount, Route, Router
from starlette.staticfiles import StaticFiles
from starlette.types import Receive, Scope, Send
from vxl_core.errors import NotFoundError, RejectedError
from vxl_core.machine import end_with_parent
from vxlib.issues import Problem

from vxl.lab import LabRecords, LabRecordsCopy, lab_records
from vxl.settings import VoxelSettings
from vxl.web.feed import FeedRelay, feed_routes, keep_reading
from vxl.web.history import History
from vxl.web.lab import LAB_OUTBOX, PREFIX, LabGateway, LabRoutes
from vxl.web.listener import Listener
from vxl.web.problems import ProblemDetails
from vxl.web.transport import Caller, Connection, Transport, WebSocketTransport
from vxl.web.uplink import (
    FROM_STATION,
    PASSED_HEADERS,
    Hello,
    Method,
    OperationRequest,
    OperationResponse,
    Refused,
    Uplink,
    UplinkIssueCode,
    UplinkUpstream,
    join_path,
    offline,
    uplink_path,
)

logger = logging.getLogger(__name__)


_API = "/api"
"""Every path of a service is under it. The other paths belong to the web app."""


RECORDS = "records.sqlite3"
"""The records file of each station, in its folder under ``stations``."""


METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
"""Every method that a window may use for an operation."""


class _Files(StaticFiles):
    """The files of a folder, read-only. While the folder does not exist, every path answers ``404``."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        await super().__call__(scope, receive, send)

    async def check_config(self) -> None:
        """Accept a folder that does not exist yet, such as a store before the first acquisition."""


class AppFiles(_Files):
    """The files of a single-page web app: a path that is no file gets ``index.html``, so that the app's own routes
    load."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != HTTPStatus.NOT_FOUND:
                raise
            return await super().get_response("index.html", scope)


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


class StationRoutes:
    """The routes every window uses for 1 station, on any server, with ``upstream`` behind them. Under ``prefix``:

    - ``/feed/state`` and ``/feed/frames``: the upstream's relay;
    - ``/acquisitions/...`` and ``/logs``: its history, when it has one;
    - ``/data/...``: its files, read-only, when it has them;
    - any other path: an operation, passed to the upstream with the headers of :data:`PASSED_HEADERS`.
      ``Vxl-Operator`` and ``Vxl-Operator-Name`` go on as they are. When the station does not answer, the answer is
      a ``502`` problem with the code ``uplink.station_offline``."""

    def __init__(self, upstream: Upstream, transport: Transport | None = None) -> None:
        self._upstream = upstream
        self._transport = transport or WebSocketTransport()
        self._ids = itertools.count()

    def routes(self, prefix: str) -> list[BaseRoute]:
        upstream = self._upstream
        routes = feed_routes(upstream.relay, self._transport, prefix)
        if upstream.history is not None:
            routes += upstream.history.routes(prefix)
        if upstream.files is not None:
            routes.append(Mount(f"{prefix}/data", _Files(directory=upstream.files, check_dir=False)))
        routes.append(Route(f"{prefix}/{{path:path}}", self._pass_on, methods=METHODS))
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
        headers = {name: value for name, value in request.headers.items() if name in PASSED_HEADERS}
        try:
            body = (await request.body()).decode()
        except UnicodeDecodeError:
            raise RejectedError("The body is not UTF-8 text.") from None
        method = cast("Method", request.method)
        operation = OperationRequest(
            request_id=next(self._ids), method=method, target=target, headers=headers, body=body
        )
        try:
            answer = await self._upstream.request(operation)
        except OSError as error:
            return offline("The station does not answer.", request.url.path, error).response()
        return Response(answer.body.encode(), status_code=answer.status, headers=answer.headers)


_TIMEOUT_S = 120.0


_CALLS_AT_ONCE = 32
"""How many calls wait for the service at once: more than the default thread pool, which the history also uses."""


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
            raise ConnectionError("The station service sent no full answer.") from error

    def _lost(self, reason: str) -> None:
        """The state feed of the service ended: close the windows' feeds until it is back."""
        if not self.relay.closed:
            logger.warning("Lost the feed of the service (%s); the windows wait for it", reason)
        self.relay.close()

    def _send(self, operation: OperationRequest) -> OperationResponse:
        connection = http.client.HTTPConnection(self._service, timeout=_TIMEOUT_S)
        body = operation.body.encode()
        try:
            connection.putrequest(operation.method, operation.target, skip_accept_encoding=True)
            for name, value in operation.headers.items():
                connection.putheader(name, value)
            if body or operation.method in ("POST", "PUT", "PATCH"):
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body or None)
            answer = connection.getresponse()
            headers = {name.lower(): value for name, value in answer.getheaders() if name.lower() in PASSED_HEADERS}
            text = answer.read().decode(errors="replace")
            return OperationResponse(request_id=operation.request_id, status=answer.status, headers=headers, body=text)
        finally:
            connection.close()


class _LocalStation:
    """This computer's station: the station service, and the lab's lists of its gateway, which answers the
    operations of the paths that it serves."""

    def __init__(self, service: ServiceUpstream, gateway: LabGateway) -> None:
        self.service = service
        self.gateway = gateway
        self.relay = service.relay
        self.history = service.history
        self.files = service.files

    async def request(self, operation: OperationRequest) -> OperationResponse:
        if self.gateway.serves(operation.target):
            return await self.gateway.request(operation)
        return await self.service.request(operation)


class Server:
    """The server of 1 computer, from ``async with`` until its end, with the parts that ``settings`` turns on.
    ``lab`` is the lab's records that the computer uses: its own lab's, or its copy of a lab on another computer.
    ``stations`` is the ``stations/`` folder of the Voxel home, with the records of each station. ``station`` is the
    address of this computer's station service, such as ``http://127.0.0.1:5600/api/stations/<id>``, with image files
    in ``data``. ``token`` proves this computer's station to a lab on another computer.

    :attr:`app` serves:

    - ``GET /api``: an empty answer: the server is there;
    - ``GET /api/stations``: every station, as ``{"items": [{"id": ..., "name": ..., "online": ...}]}``;
    - under ``/api/stations/<id>``: the :class:`StationRoutes` of that station;
    - with its own lab: the lab's routes under ``/api/lab``, ``POST /api/stations/<id>/uplink:join``, and the uplink
      sockets ``/api/stations/<id>/uplink/control``, ``/state`` and ``/frames``. A socket needs a token that the lab
      knows, else ``401``; the feed sockets also need the station's control open;
    - every path outside ``/api``: the web app in ``web``, when given, so that its pages can have addresses such as
      ``/stations/<id>/run``."""

    def __init__(
        self,
        settings: VoxelSettings,
        *,
        lab: LabRecords | LabRecordsCopy,
        stations: Path,
        station: str | None = None,
        data: Path | None = None,
        token: str | None = None,
        web: Path | None = None,
        transport: Transport | None = None,
    ) -> None:
        self._stations_dir = stations
        self._transport = transport or WebSocketTransport()
        self._upstreams: dict[str, UplinkUpstream | _LocalStation] = {}
        self._routes: dict[str, StationRoutes] = {}
        self._routers: dict[str, Router] = {}
        self._names: dict[str, str] = {}
        self._controls: set[str] = set()  # the stations whose control socket is open, from its hello to its close
        self._lab = LabRoutes(settings, lab=lab, stations=stations) if isinstance(lab, LabRecords) else None
        self._local: _LocalStation | None = None
        self._local_id: str | None = None
        self._uplink: Uplink | None = None
        self._sending: asyncio.Task[None] | None = None
        if station is not None:
            prefix = urlsplit(station).path.rstrip("/")
            if not prefix.startswith(f"{_API}/stations/"):
                raise ValueError(f"'{station}' is no address of a station service: its path is {_API}/stations/<id>")
            self._local_id = local_id = prefix.rsplit("/", 1)[1]
            if local_id != settings.id:
                raise ValueError(f"'{station}' is not the station of voxel.yaml, whose id is {settings.id}.")
            records = self._records(local_id)
            service = ServiceUpstream(station, records=records, data=data)
            outbox = stations / local_id / LAB_OUTBOX
            gateway = LabGateway(local_id, lab=lab, outbox=outbox, records=records)
            self._local = _LocalStation(service, gateway)
            self._add(local_id, self._local)
            if isinstance(lab, LabRecordsCopy):
                if not isinstance(address := settings.lab, str):
                    raise ValueError("A copy of a lab needs the address of the lab's server in voxel.yaml.")
                self._uplink = Uplink(
                    address,
                    local_id,
                    self._local,
                    records,
                    gateway=gateway,
                    copy=lab,
                    token=token,
                    transport=self._transport,
                )
        elif isinstance(lab, LabRecordsCopy):
            raise ValueError("a copy of a lab on another computer needs the station of this computer")
        routes: list[BaseRoute] = [Route(_API, self._answers), Route(f"{_API}/stations", self._listed)]
        if self._lab is not None:
            routes += [
                Route(join_path("{station_id}"), self._lab.join, methods=["POST"]),
                Mount(PREFIX, app=self._lab.app),
                *self._transport.serve(uplink_path("{station_id}", "control"), self._control, admit=self._admits),
                *self._transport.serve(uplink_path("{station_id}", "state"), self._state, admit=self._admit_feed),
                *self._transport.serve(uplink_path("{station_id}", "frames"), self._frames, admit=self._admit_feed),
            ]
        routes += [
            Mount(f"{_API}/stations/{{station_id}}", app=self._station_app),
            Route(f"{_API}/{{path:path}}", self._not_here, methods=METHODS),
        ]
        if web is not None:
            routes.append(Mount("/", AppFiles(directory=web, html=True, check_dir=False)))
        self.app = Starlette(routes=routes)
        ProblemDetails.install(self.app)

    async def __aenter__(self) -> Self:
        if self._lab is not None:
            await self._lab.__aenter__()
        if self._local is not None:
            await self._local.service.__aenter__()
            await self._local.gateway.__aenter__()
            if self._lab is not None:
                to_lab = partial(self._lab.apply_change, station_id=self._local.gateway.station_id)
                self._sending = asyncio.create_task(self._local.gateway.send_outbox(to_lab))
        if self._uplink is not None:
            await self._uplink.__aenter__()
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        if self._sending is not None:
            self._sending.cancel()
            await asyncio.gather(self._sending, return_exceptions=True)
        if self._uplink is not None:
            await self._uplink.__aexit__(kind, error, trace)
        for upstream in self._upstreams.values():
            if isinstance(upstream, UplinkUpstream):
                upstream.relay.close()
        if self._local is not None:
            await self._local.gateway.__aexit__(kind, error, trace)
            await self._local.service.__aexit__(kind, error, trace)
        if self._lab is not None:
            await self._lab.__aexit__(kind, error, trace)

    def station(self, station_id: str) -> Upstream:
        """The upstream of ``station_id``: this computer's station, or a station of the lab through its uplink, made
        the first time. Raises :class:`LookupError` without a lab of its own, for another station than this
        computer's."""
        if (found := self._upstreams.get(station_id)) is not None:
            return found
        if self._lab is None:
            raise LookupError(f"this server has no station {station_id}")
        uplinked = UplinkUpstream(station_id, self._lab, History(self._records(station_id)))
        self._add(station_id, uplinked)
        return uplinked

    def _add(self, station_id: str, upstream: UplinkUpstream | _LocalStation) -> None:
        routes = StationRoutes(upstream, self._transport)
        self._upstreams[station_id] = upstream
        self._routes[station_id] = routes
        self._routers[station_id] = Router(routes=routes.routes(""))

    def _records(self, station_id: str) -> Path:
        return self._stations_dir / station_id / RECORDS

    def _uplinked(self, station_id: str) -> UplinkUpstream | None:
        found = self._upstreams.get(station_id)
        return found if isinstance(found, UplinkUpstream) else None

    async def _known(self, station_id: str) -> bool:
        if station_id in self._upstreams or station_id in self._names:
            return True
        await self._read_names()
        return station_id in self._names

    async def _read_names(self) -> None:
        """The names of the lab's stations, from its own lab; none without one."""
        if self._lab is not None:
            listed = await asyncio.to_thread(self._lab.lab.stations.listed)
            self._names = {station.id: station.name for station in listed}

    async def _admit_feed(self, caller: Caller) -> bool:
        """A feed socket: only for a station whose control is open, with its token."""
        station = self._uplinked(caller.path_params.get("station_id", ""))
        return station is not None and station.linked and await self._admits(caller)

    async def _admits(self, caller: Caller) -> bool:
        station_id = caller.path_params["station_id"]
        if self._lab is None or station_id == self._local_id or caller.token is None:
            return False
        return await asyncio.to_thread(self._lab.admits, station_id, caller.token)

    async def _control(self, connection: Connection) -> None:
        caller = connection.caller
        station_id = caller.path_params["station_id"]
        hello = FROM_STATION.validate_json(await connection.receive())
        if not isinstance(hello, Hello):
            await connection.close("the first message on control is hello", code=1008)
            return
        station = self.station(station_id)
        if not isinstance(station, UplinkUpstream) or self._lab is None or caller.token is None:
            await connection.close("this computer's station does not uplink", code=1008)  # _admits refuses it
            return
        if station_id in self._controls:
            msg = "The lab has a live uplink with this station id."
            issue = Problem(code=UplinkIssueCode.ALREADY_CONNECTED, msg=msg)
            problem = ProblemDetails.from_issues(HTTPStatus.CONFLICT, [issue], f"{_API}/stations/{station_id}")
            await connection.send(Refused(problem=problem).model_dump_json())
            return
        self._controls.add(station_id)  # before the wait below, so a 2nd hello that comes meanwhile is refused
        try:
            answer = await asyncio.to_thread(self._lab.answer_hello, station_id, caller.token, hello)
            await connection.send(answer.model_dump_json())
            if isinstance(answer, Refused):
                return
            self._names[station_id] = hello.name
            logger.info("Station %s (%s) linked from %s", hello.name, station_id, hello.host)
            await station.serve(connection, hello)
            logger.info("Station %s (%s) unlinked", hello.name, station_id)
        finally:
            self._controls.discard(station_id)

    async def _state(self, connection: Connection) -> None:
        station = self._uplinked(connection.caller.path_params["station_id"])
        if station is not None:
            await station.relay.read_from(connection)

    async def _frames(self, connection: Connection) -> None:
        station = self._uplinked(connection.caller.path_params["station_id"])
        if station is not None:
            await station.relay.read_frames_from(connection)

    async def _station_app(self, scope: Scope, receive: Receive, send: Send) -> None:
        station_id = scope["path_params"]["station_id"]
        if not await self._known(station_id):
            if scope["type"] == "http":
                missing = NotFoundError(f"This server has no station {station_id}.")
                await ProblemDetails.from_error(missing, scope["path"]).response()(scope, receive, send)
            else:
                await send({"type": "websocket.close", "code": 1008})
            return
        self.station(station_id)
        await self._routers[station_id](scope, receive, send)

    async def _answers(self, _: Request) -> JSONResponse:
        return JSONResponse({})

    async def _listed(self, _: Request) -> JSONResponse:
        """This computer's station first, then the other stations of the lab, by name."""
        await self._read_names()
        ids = [*([self._local_id] if self._local_id else []), *(i for i in self._names if i != self._local_id)]
        items = []
        for station_id in ids:
            self.station(station_id)
            found = self._routes[station_id].listed(station_id)
            name = self._names.get(station_id, station_id)
            items.append({**found, "name": found["name"] if found["name"] != station_id else name})
        return JSONResponse({"items": items})

    async def _not_here(self, _: Request) -> Response:
        raise NotFoundError("No such path on this server.")


class ServerProgram:
    """1 run of ``vxl-server``, from its command-line arguments and ``voxel.yaml``. The flags are the same for every
    server program, so that ``vxl start`` can start another one in its place (``server.command``)."""

    def __init__(self, argv: Sequence[str] | None = None) -> None:
        parser = argparse.ArgumentParser(prog="vxl-server", description="The web front of a Voxel computer")
        parser.add_argument("--stations", type=Path, required=True, help="the folder of the records of each station")
        parser.add_argument("--station", help="the address of this computer's station service, with its path")
        parser.add_argument("--data", type=Path, help="the folder of image files to serve under /data")
        parser.add_argument("--port", type=int, required=True, help="the port that windows open")
        parser.add_argument("--host", required=True, help="the address to listen on")
        parser.add_argument("--web", type=Path, help="the folder of the built web app")
        self._args = parser.parse_args(argv)

    async def run(self) -> None:
        """Serve until the program is stopped."""
        args = self._args
        settings = VoxelSettings.load()
        server = Server(
            settings,
            lab=lab_records(settings),
            stations=args.stations,
            station=args.station,
            data=args.data,
            token=os.environ.get("VOXEL_STATION_TOKEN") or None,  # vxl start loads it from .env
            web=args.web,
        )
        async with server, Listener(server.app, host=args.host, port=args.port):
            await asyncio.Event().wait()


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    end_with_parent()
    try:
        asyncio.run(ServerProgram(argv).run())
    except KeyboardInterrupt:
        return


__all__ = [
    "METHODS",
    "RECORDS",
    "AppFiles",
    "Server",
    "ServerProgram",
    "ServiceUpstream",
    "StationRoutes",
    "Upstream",
    "main",
]


if __name__ == "__main__":
    main()
