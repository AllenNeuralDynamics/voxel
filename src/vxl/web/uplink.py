"""The uplink between a station's server and the server of its lab on another computer: its messages, and both of its
ends. :class:`Uplink` is the station's end: it answers the lab's operations and page requests, and sends the pages of
the station's records (:class:`RecordPages`, read-only). :class:`UplinkUpstream` is the lab's end: the lab's server
reaches the station through it."""

import asyncio
import itertools
import json
import logging
import socket
import sqlite3
from collections.abc import Awaitable, Callable, Coroutine
from functools import partial
from http import HTTPStatus
from importlib import metadata
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self

from pydantic import AfterValidator, Field, JsonValue, TypeAdapter
from vxl_core.acquisition import Operator
from vxl_core.files import read_only
from vxlib.issues import IssueCode, Problem, error_chain
from vxlib.schema import FrozenModel

from vxl.lab import NewPerson, NewProcedure, NewSpecimen
from vxl.lab.records import LAB_RECORD_TABLES
from vxl.replication import database_id, read_page, source_cursors
from vxl.station.records import STATION_RECORD_TABLES
from vxl.web.feed import FeedCursor, FeedRelay
from vxl.web.problems import ProblemDetails
from vxl.web.transport import Connection, ConnectionClosedError, Transport, WebSocketTransport

if TYPE_CHECKING:
    from vxl.lab import LabRecordsCopy
    from vxl.web.history import History
    from vxl.web.lab import LabGateway, LabRoutes
    from vxl.web.server import Upstream


REPLICATED_TABLES = {table.name: table for table in (*STATION_RECORD_TABLES, *LAB_RECORD_TABLES)}
"""Every replicated table, by name."""


def _replicated(name: str) -> str:
    if name not in REPLICATED_TABLES:
        raise ValueError(f"{name} is not a replicated table")
    return name


TableName = Annotated[str, AfterValidator(_replicated)]
"""The name of a replicated table (:data:`REPLICATED_TABLES`)."""


type TableCursors = dict[TableName, FeedCursor]
"""Where each table of a database is: its last counter. The stream of each is the database id, so a new database
starts again."""


type Method = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


PASSED_HEADERS = frozenset(
    {
        "allow",
        "content-type",
        "etag",
        "if-match",
        "if-none-match",
        "location",
        "vxl-feed-cursor",
        "vxl-operator",
        "vxl-operator-name",
    }
)
"""The headers an operation and its answer keep, by their lowercase names. Every other header describes 1 connection
or 1 server, so it is not passed on."""


class UplinkIssueCode(IssueCode):
    """The issues of the link between a station and its lab, and of the station server's gateway to the station."""

    VERSION = "uplink.version", "The station runs another Voxel version than the lab. Update one of them."
    JOIN_CODE = "uplink.join_code", "The join code is wrong, used or older than 1 hour. Run vxl lab invite again."
    UNKNOWN = "uplink.unknown", "The station has no token, or the lab does not know it, as it was removed."
    ALREADY_CONNECTED = "uplink.already_connected", "The lab has a live uplink with the same station id."
    STATION_OFFLINE = "uplink.station_offline", "The station does not answer. The cause says why."


def offline(msg: str, instance: str, cause: BaseException) -> ProblemDetails:
    """The ``502`` answer of a station that does not answer: ``msg`` says which, and ``cause`` is the error."""
    problem = Problem(code=UplinkIssueCode.STATION_OFFLINE, msg=msg, cause=error_chain(cause))
    return ProblemDetails.from_issues(HTTPStatus.BAD_GATEWAY, [problem], instance)


class OperationRequest(FrozenModel):
    """1 operation for a station: a window's HTTP request, without what describes 1 connection. ``target`` is the
    path under the station, with its query, as sent. ``body`` is the request's text, empty for none. ``request_id``
    matches the answer to it: each server numbers its own."""

    kind: Literal["operation_request"] = "operation_request"
    request_id: int = Field(ge=0)
    method: Method
    target: str = Field(min_length=1)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""


class OperationResponse(FrozenModel):
    """The station's answer to the :class:`OperationRequest` with the same ``request_id``: its HTTP status, the
    headers of :data:`PASSED_HEADERS` and the text of its body."""

    kind: Literal["operation_response"] = "operation_response"
    request_id: int = Field(ge=0)
    status: int = Field(ge=100, le=599)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""


class PageRequest(FrozenModel):
    """Asks for the rows of ``table`` after the counter ``after_seq``, at most ``limit`` of them."""

    kind: Literal["page_request"] = "page_request"
    table: TableName
    after_seq: int = Field(ge=0)
    limit: int = Field(gt=0)


class Page(FrozenModel):
    """1 page of a table of records, in the order of its counter. ``next_after_seq`` is the ``after_seq`` of the next
    page, ``None`` once no row is left."""

    kind: Literal["page"] = "page"
    table: TableName
    items: list[JsonValue]
    next_after_seq: int | None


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


class AddPerson(FrozenModel):
    """Add a person to the lab."""

    kind: Literal["add_person"] = "add_person"
    person: NewPerson


class AddSpecimen(FrozenModel):
    """Add a specimen to 1 experiment of the lab."""

    kind: Literal["add_specimen"] = "add_specimen"
    specimen: NewSpecimen


class RecordProcedure(FrozenModel):
    """Record a procedure in the lab: 1 task of an acquisition that ended."""

    kind: Literal["record_procedure"] = "record_procedure"
    procedure: NewProcedure


type LabChange = Annotated[AddPerson | AddSpecimen | RecordProcedure, Field(discriminator="kind")]
"""A change of the lab's records that a station asks for. A station can ask for these changes only."""


class LabChangeRequest(FrozenModel):
    """1 change that a station asks of its lab: a row of the station's outbox, and the message that carries it on
    control. ``operator`` asked for it. The lab applies it 1 time, by ``request_id``, and answers with
    :class:`LabChangeApplied` or :class:`LabChangeRefused`. No answer means: send it again later."""

    kind: Literal["lab_change"] = "lab_change"
    request_id: str = Field(min_length=1)
    operator: Operator
    change: LabChange


class LabChangeApplied(FrozenModel):
    """The lab applied the :class:`LabChangeRequest` with ``request_id``, now or before."""

    kind: Literal["lab_change_applied"] = "lab_change_applied"
    request_id: str = Field(min_length=1)


class LabChangeRefused(FrozenModel):
    """The lab does not apply the :class:`LabChangeRequest` with ``request_id``, and says why. It never will."""

    kind: Literal["lab_change_refused"] = "lab_change_refused"
    request_id: str = Field(min_length=1)
    problem: ProblemDetails


class Accepted(FrozenModel):
    """The lab takes the uplink: its name, and where each table of its records is, for the station's copy."""

    kind: Literal["accepted"] = "accepted"
    lab_name: str
    records: TableCursors


class Refused(FrozenModel):
    """The lab does not take the uplink, and says why. The lab closes control after it."""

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


type FromStation = Annotated[
    Hello | RecordsChanged | OperationResponse | PageRequest | Page | LabChangeRequest, Field(discriminator="kind")
]
"""Each side copies the other's records: the lab copies the station's, and the station copies the lab's. So
:class:`PageRequest`, :class:`Page` and :class:`RecordsChanged` go both ways."""


type FromLab = Annotated[
    Accepted
    | Refused
    | Watch
    | Unwatch
    | OperationRequest
    | PageRequest
    | Page
    | RecordsChanged
    | LabChangeApplied
    | LabChangeRefused,
    Field(discriminator="kind"),
]


FROM_STATION: TypeAdapter[FromStation] = TypeAdapter(FromStation)
"""Reads 1 message that a station sends on control."""


FROM_LAB: TypeAdapter[FromLab] = TypeAdapter(FromLab)
"""Reads 1 message that a lab sends on control."""


class JoinRequest(FrozenModel):
    """What a station sends to join a lab, as the body of ``POST /api/stations/<id>/uplink:join`` on the lab's server
    (:func:`join_path`). ``code`` is the secret part of a join code from ``vxl lab invite``, such as ``K7QF-2M9X``."""

    code: str
    name: str
    host: str
    version: str


class JoinResponse(FrozenModel):
    """The lab's answer to a good :class:`JoinRequest`: its name, and the station's token for every uplink. A bad one
    gets a ``403`` problem with the code ``uplink.join_code`` or ``uplink.version``."""

    lab_name: str
    token: str


def join_path(station_id: str) -> str:
    """The path on the lab's server that a station joins at, by HTTP ``POST``."""
    return f"/api/stations/{station_id}/uplink:join"


def uplink_path(station_id: str, socket: Literal["control", "state", "frames"]) -> str:
    """The path of 1 uplink socket on the lab's server."""
    return f"/api/stations/{station_id}/uplink/{socket}"


logger = logging.getLogger(__name__)


_TIMEOUT_S = 120.0
"""How long 1 side waits for the other's answer to 1 operation, 1 page or 1 change."""


PAGE_ROWS = 500
"""The most rows that 1 side asks for in 1 page. A page also stops at about :data:`PAGE_BYTES`."""


type _Send = Callable[[FrozenModel], Awaitable[None]]


class _Copier:
    """Keeps 1 side's copy of the other side's records up to date while control is open. It asks for each page that
    the copy lacks, with 1 page in flight, and starts again each time the other side says that its records moved on.
    ``kept`` gives where the copy is: the id of the records that it copies, and the last counter of each table, or
    ``None`` for no copy. ``write`` keeps 1 page. ``records`` is where the other side's records are now."""

    def __init__(
        self,
        name: str,
        send: _Send,
        kept: Callable[[], tuple[str, dict[str, int]] | None],
        write: Callable[[str, str, list[dict[str, Any]]], Awaitable[None]],
        records: TableCursors,
    ) -> None:
        self._name = name
        self._send = send
        self._kept = kept
        self._write = write
        self._records = records
        self._changed = asyncio.Event()
        self._page: asyncio.Future[Page] | None = None

    def moved(self, records: TableCursors) -> None:
        """The other side's records moved on to ``records``."""
        self._records = records
        self._changed.set()

    def answered(self, page: Page) -> None:
        """The other side's answer to the page in flight."""
        if self._page is not None and not self._page.done():
            self._page.set_result(page)

    def lost(self, error: BaseException) -> None:
        """Control closed: the page in flight gets no answer."""
        if self._page is not None and not self._page.done():
            self._page.set_exception(error)

    async def run(self) -> None:
        """Copy until cancelled."""
        while True:
            self._changed.clear()
            try:
                await self._catch_up()
            except (OSError, ValueError, sqlite3.Error) as error:  # TimeoutError is an OSError
                logger.warning("The copy of %s is behind: %r", self._name, error)
            await self._changed.wait()

    async def _catch_up(self) -> None:
        kept = await asyncio.to_thread(self._kept)
        for table, cursor in self._records.items():
            after = kept[1].get(table, 0) if kept is not None and kept[0] == cursor.stream_id else 0
            while after < cursor.seq:
                self._page = asyncio.get_running_loop().create_future()
                await self._send(PageRequest(table=table, after_seq=after, limit=PAGE_ROWS))
                page = await asyncio.wait_for(self._page, _TIMEOUT_S)
                await self._write(cursor.stream_id, table, [item for item in page.items if isinstance(item, dict)])
                if page.next_after_seq is None:
                    break
                after = page.next_after_seq


class _Link:
    """1 control socket of an uplink while it is open: its sends, 1 at a time, the tasks that it started, the feeds
    that the lab watches, and the changes that wait for the lab's answer."""

    def __init__(self, control: Connection) -> None:
        self.control = control
        self.watched: dict[str, asyncio.Task[None]] = {}
        self._sending = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self._answers: dict[str, asyncio.Future[LabChangeApplied | LabChangeRefused]] = {}

    async def send(self, message: FrozenModel) -> None:
        async with self._sending:
            await self.control.send(message.model_dump_json())

    def start(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def to_lab(self, request: LabChangeRequest) -> LabChangeApplied | LabChangeRefused:
        """Send ``request`` and wait for the lab's answer. Raise :class:`TimeoutError` when none comes."""
        answer = self._answers[request.request_id] = asyncio.get_running_loop().create_future()
        try:
            await self.send(request)
            return await asyncio.wait_for(answer, _TIMEOUT_S)
        finally:
            self._answers.pop(request.request_id, None)

    def answered(self, answer: LabChangeApplied | LabChangeRefused) -> None:
        """Give the lab's ``answer`` to the change that waits for it; an answer that nothing waits for is dropped."""
        if (waiting := self._answers.get(answer.request_id)) is not None and not waiting.done():
            waiting.set_result(answer)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.control.close()


class Uplink:
    """The station's side of the uplink: from ``async with`` until its end, it keeps 1 control socket open to the lab's
    server at ``lab``, such as ``http://lab-host:8080``. It dials again after 0.5 s, then doubles the wait up to 30 s.

    On control it says :class:`Hello`, then answers the lab: each operation goes to ``upstream`` in its own task, each
    page is read from ``records``, and :class:`RecordsChanged` goes out when the records move on. While control is
    open it keeps ``copy``, the station's copy of the lab's records, up to date, and it sends the outbox of
    ``gateway`` to the lab (:meth:`~vxl.web.lab.LabGateway.send_outbox`). A watched feed goes on its own socket, in
    the place that ``upstream``'s relay keeps for a lab. ``token`` proves the station."""

    def __init__(
        self,
        lab: str,
        station_id: str,
        upstream: "Upstream",
        records: Path | None,
        *,
        gateway: "LabGateway",
        copy: "LabRecordsCopy",
        token: str | None = None,
        transport: Transport | None = None,
        first_wait_s: float = 0.5,
        max_wait_s: float = 30.0,
        poll_s: float = 1.0,
    ) -> None:
        self._lab = lab.rstrip("/")
        self._station_id = station_id
        self._upstream = upstream
        self._pages = RecordPages(records) if records is not None else None
        self._gateway = gateway
        self._copy = copy
        self._token = token
        self._transport = transport or WebSocketTransport()
        self._waits = (first_wait_s, max_wait_s)
        self._poll_s = poll_s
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
        first, most = self._waits
        wait = first
        loop = asyncio.get_running_loop()
        while True:
            opened = loop.time()
            try:
                await self._run()
            except Exception as error:  # such as a lab that is not there, or that refuses the token
                logger.warning("The uplink to %s ended: %r", self._lab, error)
            if loop.time() - opened >= most:
                wait = first
            await asyncio.sleep(wait)
            wait = min(wait * 2, most)

    async def _run(self) -> None:
        """1 control socket, from its dial until it closes."""
        link = _Link(await self._transport.connect(self._address("control"), token=self._token))
        copier: _Copier | None = None
        try:
            if (linked := await self._hello(link)) is None:
                return
            answer, records = linked
            copier = _Copier(
                f"the lab {answer.lab_name}", link.send, self._copy.copied, self._copy.write_page, answer.records
            )
            link.start(copier.run())
            link.start(self._tell_changes(link.send, records))
            link.start(self._gateway.send_outbox(link.to_lab))
            async for data in link.control:
                self._take(link, copier, FROM_LAB.validate_json(data))
        finally:
            if copier is not None:
                copier.lost(ConnectionError("the uplink closed"))
            await link.close()

    async def _hello(self, link: _Link) -> tuple[Accepted, TableCursors] | None:
        """Say hello to the lab with the cursors of the station's records: the lab's answer and those cursors, or
        ``None`` when the lab refuses the station."""
        await self._feed_open()
        records = await self._cursors()
        await link.send(
            Hello(name=self._name(), host=socket.gethostname(), version=metadata.version("vxl"), records=records)
        )
        answer = FROM_LAB.validate_json(await link.control.receive())
        if isinstance(answer, Refused):
            logger.error("The lab refused the uplink: %s", answer.problem.detail)
            return None
        if not isinstance(answer, Accepted):
            raise ValueError(f"the lab answered {answer.kind} to hello")
        logger.info("Linked to the lab %s at %s", answer.lab_name, self._lab)
        return answer, records

    def _take(self, link: _Link, copier: _Copier, message: FromLab) -> None:
        """Act on 1 message of the lab."""
        match message:
            case Watch(feed=feed) if feed not in link.watched:
                link.watched[feed] = link.start(self._send_feed(feed))
            case Unwatch(feed=feed) if feed in link.watched:
                link.watched.pop(feed).cancel()
            case OperationRequest():
                link.start(self._answer(link.send, message))
            case PageRequest():
                link.start(self._page(link.send, message))
            case Page():
                copier.answered(message)
            case RecordsChanged(records=moved):
                copier.moved(moved)
            case LabChangeApplied() | LabChangeRefused():
                link.answered(message)
            case _:
                pass

    async def _answer(self, send: _Send, operation: OperationRequest) -> None:
        try:
            answer = await self._upstream.request(operation)
        except OSError as error:
            problem = offline("The station service does not answer.", operation.target, error)
            headers = {"content-type": "application/problem+json"}
            body = problem.model_dump_json(exclude_none=True)
            answer = OperationResponse(request_id=operation.request_id, status=502, headers=headers, body=body)
        await send(answer)

    async def _page(self, send: _Send, request: PageRequest) -> None:
        if self._pages is None:
            await send(Page(table=request.table, items=[], next_after_seq=None))
            return
        await send(await asyncio.to_thread(self._pages.page, request))

    async def _tell_changes(self, send: _Send, told: TableCursors) -> None:
        """Send :class:`RecordsChanged` each time the records move on."""
        while True:
            await asyncio.sleep(self._poll_s)
            now = await self._cursors()
            if now != told:
                await send(RecordsChanged(records=now))
                told = now

    async def _send_feed(self, feed: Literal["state", "frames"]) -> None:
        """Send ``feed`` on its own socket until the lab stops watching it; dial again when it closes."""
        relay = self._upstream.relay
        write = relay.write_to_lab if feed == "state" else relay.write_frames_to_lab
        while True:
            try:
                connection = await self._transport.connect(self._address(feed), token=self._token)
                try:
                    await write(connection)
                finally:
                    await connection.close()
            except (OSError, ConnectionClosedError) as error:
                logger.debug("The uplink's %s socket ended: %r", feed, error)
            await asyncio.sleep(self._waits[0])

    async def _feed_open(self, most_s: float = 10.0) -> None:
        """Wait until the relay has the station's feed, which holds the station's name, for at most ``most_s``."""
        for _ in range(round(most_s / 0.1)):  # the relay has no event for it: it opens with the first full message
            if not self._upstream.relay.closed:
                return
            await asyncio.sleep(0.1)

    async def _cursors(self) -> TableCursors:
        return {} if self._pages is None else await asyncio.to_thread(self._pages.cursors)

    def _name(self) -> str:
        info = self._upstream.relay.snapshot().topics.get(f"stations.{self._station_id}.station")
        name = info.get("name") if isinstance(info, dict) else None
        return name if isinstance(name, str) and name else self._station_id

    def _address(self, socket_name: Literal["control", "state", "frames"]) -> str:
        return self._lab + uplink_path(self._station_id, socket_name)


class _WatchedRelay(FeedRelay):
    """A relay that calls ``watch`` when its first frame reader comes, and ``unwatch`` when its last one goes, so the
    station sends frames only while a window shows them."""

    def __init__(self, watch: Callable[[], None], unwatch: Callable[[], None]) -> None:
        super().__init__()
        self._watch, self._unwatch = watch, unwatch
        self.frame_windows = 0

    async def write_frames_to(self, connection: Connection) -> None:
        self.frame_windows += 1
        if self.frame_windows == 1:
            self._watch()
        try:
            await super().write_frames_to(connection)
        finally:
            self.frame_windows -= 1
            if self.frame_windows == 0:
                self._unwatch()


class UplinkUpstream:
    """1 station on the lab's server, through its uplink. Windows read :attr:`relay`, which the station's state and
    frames sockets fill. Operations go on the control socket, each with its own request id, and wait at most
    :data:`_TIMEOUT_S`. ``history`` reads the lab's copy of the station's records, which this upstream keeps up
    to date in ``lab``'s copies, 1 page at a time. It also answers the station's copy of the lab's records,
    tells the station when they move on, and gives each change of the station's outbox to ``lab``
    (:meth:`~vxl.web.lab.LabRoutes.apply_change`). Files are not on this server."""

    def __init__(self, station_id: str, lab: "LabRoutes", history: "History") -> None:
        self.station_id = station_id
        self._lab = lab
        self._watched = _WatchedRelay(
            lambda: self._tell(Watch(feed="frames")), lambda: self._tell(Unwatch(feed="frames"))
        )
        self.relay: FeedRelay = self._watched
        self.history: History | None = history
        self.files: Path | None = None
        self._control: Connection | None = None
        self._sending = asyncio.Lock()
        self._ids = itertools.count()
        self._waiting: dict[int, asyncio.Future[OperationResponse]] = {}
        self._background: set[asyncio.Task[None]] = set()

    @property
    def linked(self) -> bool:
        """Whether the station's control socket is open."""
        return self._control is not None

    async def request(self, operation: OperationRequest) -> OperationResponse:
        if self._control is None:
            raise ConnectionError("the station's uplink is not open")
        request_id = next(self._ids)
        future: asyncio.Future[OperationResponse] = asyncio.get_running_loop().create_future()
        self._waiting[request_id] = future
        try:
            await self._send(operation.model_copy(update={"request_id": request_id}))
            answer = await asyncio.wait_for(future, _TIMEOUT_S)
        except TimeoutError:
            raise TimeoutError(f"the station did not answer in {_TIMEOUT_S:.0f} s") from None
        finally:
            self._waiting.pop(request_id, None)
        return answer.model_copy(update={"request_id": operation.request_id})

    async def serve(self, control: Connection, hello: Hello) -> None:
        """Serve the station's control socket after the lab accepted it, until it closes."""
        self._control = control
        copies = self._lab.copies

        async def keep(source_id: str, table: str, rows: list[dict[str, Any]]) -> None:
            await asyncio.to_thread(copies.write, self.station_id, source_id, table, rows)

        name = f"station {self.station_id}"
        copier = _Copier(name, self._send, partial(copies.cursors, self.station_id), keep, hello.records)
        running = {asyncio.create_task(copier.run()), asyncio.create_task(self._tell_lab_changes())}
        answering: set[asyncio.Task[None]] = set()

        def start(work: Coroutine[Any, Any, None]) -> None:
            task = asyncio.create_task(work)
            answering.add(task)
            task.add_done_callback(answering.discard)

        try:
            await self._send(Watch(feed="state"))
            if self._watched.frame_windows:
                await self._send(Watch(feed="frames"))
            async for data in control:
                match FROM_STATION.validate_json(data):
                    case OperationResponse() as answer:
                        if (future := self._waiting.get(answer.request_id)) and not future.done():
                            future.set_result(answer)
                    case Page() as page:
                        copier.answered(page)
                    case RecordsChanged(records=records):
                        copier.moved(records)
                    case PageRequest() as request:
                        start(self._lab_page(request))
                    case LabChangeRequest() as request:
                        start(self._apply(request))
                    case _:
                        pass
        finally:
            self._control = None
            lost = ConnectionError("the station's uplink closed")
            copier.lost(lost)
            for task in (*running, *answering):
                task.cancel()
            await asyncio.gather(*running, *answering, return_exceptions=True)
            for future in self._waiting.values():
                if not future.done():
                    future.set_exception(lost)
            self.relay.close()

    async def _lab_page(self, request: PageRequest) -> None:
        """Answer the station's copy with 1 page of the lab's records."""
        try:
            rows = await asyncio.to_thread(self._lab.lab.page, request.table, request.after_seq, request.limit + 1)
        except ValueError:  # not a table of the lab's records
            rows = []
        await self._send(_paged(request, rows))

    async def _tell_lab_changes(self) -> None:
        """Send :class:`RecordsChanged` to the station each time the lab's records move on."""
        changed = asyncio.Event()

        async def note(_: int) -> None:
            changed.set()

        stop = self._lab.lab.changes.subscribe(note)
        try:
            while True:
                await changed.wait()
                changed.clear()
                await self._send(RecordsChanged(records=await asyncio.to_thread(self._lab.lab_cursors)))
        finally:
            stop()

    async def _apply(self, request: LabChangeRequest) -> None:
        """Apply 1 change of the station's outbox, and give the station the answer. When the lab cannot apply it now,
        the station gets no answer, and sends it again later."""
        try:
            answer = await self._lab.apply_change(request, self.station_id)
        except Exception as error:  # anything: the change waits in the station's outbox
            logger.warning(
                "The lab could not apply %s of station %s now: %r", request.request_id, self.station_id, error
            )
            return
        await self._send(answer)

    async def _send(self, message: FrozenModel) -> None:
        control = self._control
        if control is None:
            raise ConnectionError("the station's uplink is not open")
        async with self._sending:
            await control.send(message.model_dump_json())

    def _tell(self, message: Watch | Unwatch) -> None:
        """Send ``message`` when control is open; the next control sends what is needed anyway."""
        if self._control is None:
            return
        task = asyncio.get_running_loop().create_task(self._send(message))
        self._background.add(task)
        task.add_done_callback(self._background.discard)


PAGE_BYTES = 256 * 1024
"""About the most that 1 page of records holds, so a page never holds up a message behind it for long."""


class RecordPages:
    """Reads the ``records.sqlite3`` of a station, read-only, in pages that the lab copies: each table in the order of
    its counter. An item is 1 row as stored, column by column, so a copy writes it back as it is. A
    page holds at most ``limit`` rows and about :data:`PAGE_BYTES`, but always 1 row when 1 is left."""

    def __init__(self, path: Path) -> None:
        self._path = path.resolve()

    def page(self, request: PageRequest) -> Page:
        """The rows that ``request`` asks for."""
        table = REPLICATED_TABLES[request.table]
        connection = read_only(self._path)
        try:
            return _paged(request, read_page(connection, table, request.after_seq, request.limit + 1))
        finally:
            connection.close()

    def cursors(self) -> TableCursors:
        """Where each table of :data:`~vxl.station.records.STATION_RECORD_TABLES` is now."""
        connection = read_only(self._path)
        try:
            source = database_id(connection)
            found = source_cursors(connection, STATION_RECORD_TABLES)
        finally:
            connection.close()
        return {table: FeedCursor(stream_id=source, seq=seq) for table, seq in found.items()}


def _paged(request: PageRequest, rows: list[dict[str, Any]]) -> Page:
    """The page that ``request`` asks for, from ``rows``: the rows after its counter, read with 1 row more than its
    limit. It holds at most ``limit`` rows and about :data:`PAGE_BYTES`, but always 1 row when 1 is left."""
    counter = REPLICATED_TABLES[request.table].counter
    items: list[dict[str, Any]] = []
    size = 0
    for row in rows[: request.limit]:
        size += len(json.dumps(row))
        if items and size > PAGE_BYTES:
            break
        items.append(row)
    more = len(rows) > len(items)
    return Page(table=request.table, items=list(items), next_after_seq=items[-1][counter] if more else None)


__all__ = [
    "FROM_LAB",
    "FROM_STATION",
    "PAGE_BYTES",
    "PAGE_ROWS",
    "PASSED_HEADERS",
    "REPLICATED_TABLES",
    "Accepted",
    "AddPerson",
    "AddSpecimen",
    "FromLab",
    "FromStation",
    "Hello",
    "JoinRequest",
    "JoinResponse",
    "LabChange",
    "LabChangeApplied",
    "LabChangeRefused",
    "LabChangeRequest",
    "Method",
    "OperationRequest",
    "OperationResponse",
    "Page",
    "PageRequest",
    "RecordPages",
    "RecordProcedure",
    "RecordsChanged",
    "Refused",
    "TableCursors",
    "TableName",
    "Unwatch",
    "Uplink",
    "UplinkIssueCode",
    "UplinkUpstream",
    "Watch",
    "join_path",
    "logger",
    "offline",
    "uplink_path",
]
