"""Bidirectional Station and Hub links. Control, state and frames use separate sockets."""

import asyncio
import itertools
import logging
import socket
import sqlite3
from collections.abc import Awaitable, Callable, Coroutine
from functools import partial
from http import HTTPStatus
from importlib import metadata
from types import TracebackType
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self, overload

from fastapi import APIRouter
from pydantic import Field, TypeAdapter
from starlette.responses import Response
from vxlib.issues import Problem
from vxlib.reactivity import Readable
from vxlib.schema import FrozenModel

from vxl_app.api.operations import OperationRequest, OperationResponse
from vxl_app.api.problems import PROBLEM_RESPONSES, ProblemDetails
from vxl_app.api.transport import Caller, Connection, ConnectionClosedError, Transport
from vxl_app.db.replication import Page, PageRequest, Replicator, TableCursors
from vxl_app.server.hub import answer_hub
from vxl_app.server.stations import StationClient, Stations
from vxl_app.settings import JoinRequest, JoinResponse, UplinkIssueCode, join_path, uplink_path
from vxl_app.station.db import StationReplicas

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.types import ASGIApp

    from vxl_app.hub.db import HubDatabase, HubReplica

logger = logging.getLogger(__name__)


# === Messages ===


class Hello(FrozenModel):
    """The first message on control: the station, and where each table of its records is."""

    kind: Literal["hello"] = "hello"
    name: str
    host: str
    version: str
    records: TableCursors


class RecordsChanged(FrozenModel):
    """The station's records moved on: where each table is now."""

    kind: Literal["records_changed"] = "records_changed"
    records: TableCursors


class Accepted(FrozenModel):
    """The hub takes the uplink: its name, and where each table of its records is, for the station's replica."""

    kind: Literal["accepted"] = "accepted"
    hub_name: str
    records: TableCursors


class Refused(FrozenModel):
    """The hub does not take the uplink, and says why. The hub closes control after it."""

    kind: Literal["refused"] = "refused"
    problem: ProblemDetails


class Watch(FrozenModel):
    """Start sending ``feed`` on its uplink socket."""

    kind: Literal["watch"] = "watch"
    feed: Literal["state", "frames"]


class Unwatch(FrozenModel):
    """Stop sending ``feed``: close its uplink socket."""

    kind: Literal["unwatch"] = "unwatch"
    feed: Literal["state", "frames"]


type UplinkRequest = Annotated[OperationRequest | PageRequest, Field(discriminator="kind")]
"""What 1 end asks of the other. Each end replicates the other's records, so both ask for pages. Both pass operations
on: the hub's windows reach the station, and the station's windows and its outbox reach the hub's routes."""


type UplinkReply = Annotated[OperationResponse | Page, Field(discriminator="kind")]
"""The answer to an :data:`UplinkRequest`."""


class Ask(FrozenModel):
    """1 request on control. ``request_id`` matches the :class:`Answer` to it: each end numbers its own."""

    kind: Literal["ask"] = "ask"
    request_id: int = Field(ge=0)
    request: UplinkRequest


class Answer(FrozenModel):
    """The answer to the :class:`Ask` with the same ``request_id``."""

    kind: Literal["answer"] = "answer"
    request_id: int = Field(ge=0)
    answer: UplinkReply


type UplinkMessage = Annotated[
    Hello | Accepted | Refused | Watch | Unwatch | RecordsChanged | Ask | Answer, Field(discriminator="kind")
]
"""1 message on control. The station says :class:`Hello` first; the hub answers :class:`Accepted` or
:class:`Refused`. Only the hub says :class:`Watch` and :class:`Unwatch`. Both ends say the rest."""


UPLINK_MESSAGE: TypeAdapter[UplinkMessage] = TypeAdapter(UplinkMessage)
"""Reads 1 message on control."""


# === Ends ===


_TIMEOUT_S = 120.0
"""How long 1 side waits for the other's answer to 1 operation, 1 page or 1 change."""


_REPLIES: dict[str, frozenset[str]] = {
    "operation_request": frozenset({"operation_response"}),
    "page_request": frozenset({"page"}),
}
"""The kinds of answer that fit each kind of request."""


class _Peer:
    """1 end of an open control socket, on either side. It sends 1 message at a time. :meth:`ask` sends a request
    and waits for its answer. Each request of the other end goes to ``answer`` in its own task, and the result goes
    back; when ``answer`` raises, the other end gets no answer and asks again later. Every other message goes to
    ``hear``. When control closes, each request that waits fails, and the tasks stop. The owner of control closes
    it."""

    def __init__(
        self,
        control: Connection,
        answer: Callable[[UplinkRequest], Awaitable[UplinkReply]],
        hear: Callable[[UplinkMessage], None],
    ) -> None:
        self.control = control
        self._answer = answer
        self._hear = hear
        self._sending = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self._ids = itertools.count()
        self._waiting: dict[int, asyncio.Future[UplinkReply]] = {}

    async def send(self, message: FrozenModel) -> None:
        async with self._sending:
            await self.control.send(message.model_dump_json())

    def start(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Run ``work`` until control closes."""
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    @overload
    async def ask(self, request: OperationRequest) -> OperationResponse: ...
    @overload
    async def ask(self, request: PageRequest) -> Page: ...
    async def ask(self, request: UplinkRequest) -> UplinkReply:
        """The other end's answer to ``request``. Raise :class:`TimeoutError` when none comes, and
        :class:`ConnectionError` when control closes first."""
        request_id = next(self._ids)
        waiting = self._waiting[request_id] = asyncio.get_running_loop().create_future()
        try:
            await self.send(Ask(request_id=request_id, request=request))
            found = await asyncio.wait_for(waiting, _TIMEOUT_S)
        except ConnectionClosedError as error:
            raise ConnectionError("The uplink closed before the request was sent.") from error
        except TimeoutError:
            raise TimeoutError(f"the other end did not answer in {_TIMEOUT_S:.0f} s") from None
        finally:
            self._waiting.pop(request_id, None)
        if found.kind not in _REPLIES[request.kind]:
            raise ValueError(f"the other end answered {found.kind} to {request.kind}")
        return found

    async def run(self) -> None:
        """Read control until it closes."""
        try:
            async for data in self.control:
                match message := UPLINK_MESSAGE.validate_json(data):
                    case Answer(request_id=request_id, answer=found):
                        if (waiting := self._waiting.get(request_id)) is not None and not waiting.done():
                            waiting.set_result(found)
                    case Ask():
                        self.start(self._reply(message))
                    case _:
                        self._hear(message)
        finally:
            lost = ConnectionError("the uplink closed")
            for waiting in self._waiting.values():
                if not waiting.done():
                    waiting.set_exception(lost)
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _reply(self, asked: Ask) -> None:
        try:
            found = await self._answer(asked.request)
        except Exception as error:  # anything: the other end asks again later
            logger.warning("No answer to %s %s now: %r", asked.request.kind, asked.request_id, error)
            return
        await self.send(Answer(request_id=asked.request_id, answer=found))

    async def tell_changes[T](
        self, changes: Readable[T], cursors: Callable[[], Awaitable[TableCursors]], sent: TableCursors
    ) -> None:
        """Subscribe before checking the initial value, including any changes during the handshake."""
        changed = asyncio.Event()
        stop = changes.subscribe(lambda _: changed.set())
        try:
            while True:
                changed.clear()
                try:
                    current = await cursors()
                except (OSError, sqlite3.Error) as error:
                    logger.warning("Could not read replication cursors: %s", error)
                    await asyncio.sleep(1)
                    continue
                if current != sent:
                    await self.send(RecordsChanged(records=current))
                    sent = current
                await changed.wait()
        finally:
            stop()


class HubConnection:
    """A Station server's outgoing Hub connection, including reconnects and the local Hub replica."""

    def __init__(
        self, hub: str, station: StationClient, replica: "HubReplica", *, token: str | None, transport: Transport
    ) -> None:
        self._station = station
        self._replica = replica
        self._peer: _Peer | None = None
        self._hub = hub.rstrip("/")
        self._token = token
        self._transport = transport
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        self._task = asyncio.create_task(self._keep())
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _keep(self) -> None:
        first, most = 0.5, 30.0
        wait = first
        loop = asyncio.get_running_loop()
        while True:
            opened = loop.time()
            try:
                await self._run()
            except Exception as error:  # such as a hub that is not there, or that refuses the token
                logger.warning("The uplink to %s ended: %r", self._hub, error)
            if loop.time() - opened >= most:
                wait = first
            await asyncio.sleep(wait)
            wait = min(wait * 2, most)

    async def _run(self) -> None:
        """1 control socket, from its dial until it closes."""
        control = await self._dial("control")
        try:
            hello = Hello(
                name=self._station.registration.name,
                host=socket.gethostname(),
                version=metadata.version("vxl-app"),
                records=self._station.cursors.value,
            )
            await control.send(hello.model_dump_json())
            answer = UPLINK_MESSAGE.validate_json(await control.receive())
            if isinstance(answer, Refused):
                logger.error("The hub refused the uplink: %s", answer.problem.detail)
                return
            if not isinstance(answer, Accepted):
                raise ValueError(f"the hub answered {answer.kind} to hello")
            logger.info("Linked to the hub %s at %s", answer.hub_name, self._hub)
            await self._serve(control, hello, answer)
        finally:
            await control.close()

    async def _dial(self, socket_name: Literal["control", "state", "frames"]) -> Connection:
        address = self._hub + uplink_path(self._station.id, socket_name)
        return await self._transport.connect(address, token=self._token)

    async def ask_hub(self, operation: OperationRequest) -> OperationResponse:
        if self._peer is None:
            raise ConnectionError("The uplink to the Hub is closed.")
        return await self._peer.ask(operation)

    async def _serve(self, control: Connection, hello: Hello, accepted: Accepted) -> None:
        watched: dict[str, asyncio.Task[None]] = {}

        def hear(message: UplinkMessage) -> None:
            match message:
                case Watch(feed=feed) if feed not in watched:
                    watched[feed] = peer.start(self._send_feed(feed))
                case Unwatch(feed=feed) if feed in watched:
                    watched.pop(feed).cancel()
                case RecordsChanged(records=moved):
                    replicator.moved(moved)
                case _:
                    pass

        peer = _Peer(control, self._answer, hear)
        name = f"the hub {accepted.hub_name}"
        replicator = Replicator(name, peer.ask, self._replica.replicated, self._replica.write_page, accepted.records)
        peer.start(replicator.run())
        peer.start(peer.tell_changes(self._station.cursors, self._cursors, hello.records))
        self._peer = peer
        try:
            await peer.run()
        finally:
            self._peer = None

    async def _cursors(self) -> TableCursors:
        return self._station.cursors.value

    async def _answer(self, request: UplinkRequest) -> UplinkReply:
        match request:
            case OperationRequest():
                return await self._station.request(request)
            case PageRequest():
                return await self._station.history.replication_page(request)

    async def _send_feed(self, feed: Literal["state", "frames"]) -> None:
        """Send ``feed`` on its own socket until the hub stops watching it; dial again when it closes."""
        relay = self._station.feeds
        stream = relay.state if feed == "state" else relay.frames
        while True:
            try:
                connection = await self._dial(feed)
                try:
                    await stream.write_to_hub(connection)
                finally:
                    await connection.close()
            except (OSError, ConnectionClosedError) as error:
                logger.debug("The uplink's %s socket ended: %r", feed, error)
            await asyncio.sleep(0.5)


class StationUplinks:
    """Accept incoming links for registered remote Stations. The directory owns their history and feeds."""

    def __init__(
        self, hub: "HubDatabase", *, name: str, app: "ASGIApp", stations: Stations, transport: Transport
    ) -> None:
        self.hub = hub
        self.name = name
        self.app = app
        self.stations = stations
        self.transport = transport
        self._local_id = stations.local.id if stations.local else None
        self.replicas = StationReplicas(stations.directory, self._local_id)
        self._controls: set[str] = set()
        self._feeds: dict[str, set[Connection]] = {}

    async def _serve(self, station: StationClient, control: Connection, hello: Hello, accepted: Accepted) -> None:
        async def answer(request: UplinkRequest) -> UplinkReply:
            match request:
                case OperationRequest():
                    return await answer_hub(self.app, request, station.id)
                case PageRequest():
                    return await self.hub.replication_page(request)

        def hear(message: UplinkMessage) -> None:
            if isinstance(message, RecordsChanged):
                replicator.moved(message.records)

        def watch(reading: bool) -> None:
            peer.start(peer.send(Watch(feed="frames") if reading else Unwatch(feed="frames")))

        peer = _Peer(control, answer, hear)
        replicator = Replicator(
            f"station {station.id}",
            peer.ask,
            partial(self.replicas.cursors, station.id),
            partial(self.replicas.write_page, station.id),
            hello.records,
        )
        with station.attach(peer.ask, control.close):
            sockets = self._feeds[station.id] = set[Connection]()
            station.feeds.frames.start_over()
            stop = station.feeds.frames.has_readers.subscribe(watch)
            try:
                await peer.send(Watch(feed="state"))
                peer.start(replicator.run())
                peer.start(peer.tell_changes(self.hub.changes, self.hub.cursors, accepted.records))
                await peer.run()
            finally:
                stop()
                self._feeds.pop(station.id)
                await asyncio.gather(*(socket.close() for socket in sockets), return_exceptions=True)

    async def join(self, request: "Request") -> Response:
        """``POST`` a :class:`JoinRequest`. Its answer is a :class:`JoinResponse`, or a ``403`` problem."""
        asked = JoinRequest.model_validate_json(await request.body())
        station_id = request.path_params["station_id"]
        if asked.version != (ours := metadata.version("vxl-app")):
            msg = f"The station runs Voxel {asked.version} and the hub runs {ours}: update one of them."
            return _refusal(UplinkIssueCode.VERSION, msg, station_id).response()
        token = await self.hub.write(self.hub.stations.join, asked.code, station_id, asked.host, asked.version)
        if token is None:
            msg = "The join code is wrong, used or older than 1 hour: run vxl hub invite again."
            return _refusal(UplinkIssueCode.JOIN_CODE, msg, station_id).response()
        answer = JoinResponse(hub_name=self.name, token=token)
        return Response(answer.model_dump_json(), media_type="application/json")

    async def _hello(self, station_id: str, token: str, hello: Hello) -> Accepted | Refused:
        """The hub's answer to the ``hello`` of the station ``station_id`` with ``token``: it takes the uplink when the
        station runs the same Voxel and the hub knows the token."""
        if hello.version != (ours := metadata.version("vxl-app")):
            msg = f"The station runs Voxel {hello.version} and the hub runs {ours}: update one of them."
            return Refused(problem=_refusal(UplinkIssueCode.VERSION, msg, station_id))
        if not await self.hub.read(self.hub.stations.knows, station_id, token):
            msg = "The hub does not know this station: join it with a code from vxl hub invite."
            return Refused(problem=_refusal(UplinkIssueCode.UNKNOWN, msg, station_id))
        await self.hub.write(self.hub.stations.seen, station_id, hello.host, hello.version)
        return Accepted(hub_name=self.name, records=await self.hub.cursors())

    async def admit_feed(self, caller: Caller) -> bool:
        """A feed socket: only for a station whose control is open, with its token."""
        return caller.path_params.get("station_id") in self._feeds and await self.admits(caller)

    async def admits(self, caller: Caller) -> bool:
        station_id = caller.path_params["station_id"]
        if station_id == self._local_id or caller.token is None:
            return False
        return await self.hub.read(self.hub.stations.knows, station_id, caller.token)

    async def control(self, connection: Connection) -> None:
        caller = connection.caller
        station_id = caller.path_params["station_id"]
        hello = UPLINK_MESSAGE.validate_json(await connection.receive())
        if not isinstance(hello, Hello) or caller.token is None:
            await connection.close("the first message on control is hello", code=1008)
            return
        if station_id in self._controls:
            msg = "The hub has a live uplink with this station id."
            issue = Problem(code=UplinkIssueCode.ALREADY_CONNECTED, msg=msg)
            problem = ProblemDetails.from_issues(HTTPStatus.CONFLICT, [issue], f"/api/stations/{station_id}")
            await connection.send(Refused(problem=problem).model_dump_json())
            return
        self._controls.add(station_id)  # before the wait below, so a 2nd hello that comes meanwhile is refused
        try:
            answer = await self._hello(station_id, caller.token, hello)
            await connection.send(answer.model_dump_json())
            if isinstance(answer, Refused):
                return
            logger.info("Station %s (%s) linked from %s", hello.name, station_id, hello.host)
            await self._serve(await self.stations.get(station_id), connection, hello, answer)
            logger.info("Station %s (%s) unlinked", hello.name, station_id)
        finally:
            self._controls.discard(station_id)

    async def feed(self, connection: Connection, *, frames: bool) -> None:
        station_id = connection.caller.path_params["station_id"]
        sockets = self._feeds.get(station_id)
        if sockets is None:
            return
        station = await self.stations.find(station_id)
        if station is None or self._feeds.get(station_id) is not sockets:
            return
        sockets.add(connection)
        stream = station.feeds.frames if frames else station.feeds.state
        try:
            await stream.read_from(connection)
        finally:
            sockets.discard(connection)
            if self._feeds.get(station_id) is sockets and not stream.has_sources:
                if frames:
                    stream.start_over()
                else:
                    stream.close()


def _refusal(code: UplinkIssueCode, msg: str, station_id: str) -> ProblemDetails:
    """The ``403`` answer of a station that the hub does not take."""
    issue = Problem(code=code, msg=msg)
    return ProblemDetails.from_issues(HTTPStatus.FORBIDDEN, [issue], f"/api/stations/{station_id}")


def uplink_router(uplinks: StationUplinks) -> APIRouter:
    """The routes of ``uplinks``, on the hub's server: the join of a station (:func:`join_path`) and its 3 sockets
    (:func:`uplink_path`)."""
    router = APIRouter(responses=PROBLEM_RESPONSES, redirect_slashes=False)
    router.add_route(join_path("{station_id}"), uplinks.join, methods=["POST"])
    serve, station = uplinks.transport.serve, "{station_id}"
    router.routes.extend(serve(uplink_path(station, "control"), uplinks.control, admit=uplinks.admits))
    router.routes.extend(
        serve(uplink_path(station, "state"), partial(uplinks.feed, frames=False), admit=uplinks.admit_feed)
    )
    router.routes.extend(
        serve(uplink_path(station, "frames"), partial(uplinks.feed, frames=True), admit=uplinks.admit_feed)
    )
    return router
