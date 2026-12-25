"""Stable Station clients, the local service proxy and the server's Station directory."""

import asyncio
import http.client
import logging
import sqlite3
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, JsonValue
from vxlib.issues import NotFoundError
from vxlib.reactivity import Cell
from vxlib.schema import StreamCursor

from vxl_app.api.feed import FeedPublisher, FeedRelay
from vxl_app.api.operations import PASSED_HEADERS, OperationRequest, OperationResponse
from vxl_app.api.problems import ProblemDetails
from vxl_app.api.station import SessionInfo, StationStatus
from vxl_app.api.transport import WebSocketTransport
from vxl_app.db.base import RECORDS
from vxl_app.db.replication import HubTable, TableCursors
from vxl_app.hub.db import HubDatabase, HubReader
from vxl_app.hub.stations import HubStation
from vxl_app.server.history import AcquisitionChanges, ListedInstrument, StationHistory
from vxl_app.server.outbox import StationOutbox
from vxl_app.settings import UplinkIssueCode

if TYPE_CHECKING:
    from starlette.staticfiles import StaticFiles

    from vxl_app.settings import StationComputer

logger = logging.getLogger(__name__)
type RequestHandler = Callable[[OperationRequest], Awaitable[OperationResponse]]

_TIMEOUT_S = 120.0


_CALLS_AT_ONCE = 32
"""How many calls wait for the service at once: independent of database reads."""


class ListedStation(BaseModel):
    """One station on the Hub feed and in the station list. Its instruments include archived ones."""

    id: str
    name: str
    online: bool
    status: StationStatus | None
    session: SessionInfo | None
    activities: list[str]
    instruments: list[ListedInstrument]
    host: str
    version: str
    last_seen_at: int | None


class StationClient:
    """One known Station. History and feed identity survive a dropped control connection."""

    def __init__(self, registration: HubStation, history: StationHistory) -> None:
        self.id: Final = registration.id
        self.history: Final = history
        self.registration = registration
        self.feeds: Final = FeedRelay()
        self.files: StaticFiles | None = None
        self._send: RequestHandler | None = None
        self._disconnect: Callable[[], Awaitable[None]] | None = None
        self.cursors = Cell[TableCursors]({})
        self.acquisitions: AcquisitionChanges | None = None
        self._inventory: tuple[StreamCursor | None, list[ListedInstrument]] | None = None
        self._loading = asyncio.Lock()

    @property
    def online(self) -> bool:
        return not self.feeds.state.closed

    @property
    def linked(self) -> bool:
        """There is a route to the Station server, even if its instrument service is offline."""
        return self._send is not None

    @contextmanager
    def attach(self, send: RequestHandler, disconnect: Callable[[], Awaitable[None]] | None = None) -> Generator[None]:
        """Bind requests to this transport for its lifetime. History survives disconnects."""
        if self.linked:
            raise RuntimeError(f"Station {self.id} already has a transport.")
        self._send, self._disconnect = send, disconnect
        try:
            yield
        finally:
            self._send = self._disconnect = None
            self.feeds.close()

    async def request(self, operation: OperationRequest) -> OperationResponse:
        if self._send is None:
            raise ConnectionError("The Station's uplink is closed.")
        return await self._send(operation)

    async def close(self) -> None:
        disconnect = self._disconnect
        self._send = self._disconnect = None
        self.feeds.close()
        try:
            if disconnect:
                await disconnect()
        finally:
            await asyncio.to_thread(self.history.close)

    def _topic(self, topic: str) -> object:
        """The last value of 1 topic of the station's feed, else ``None``."""
        return self.feeds.state.snapshot().topics.get(f"stations.{self.id}.{topic}")

    async def summary(self) -> ListedStation:
        """Read live state on every request. Reload inventory only when the instrument cursor changes."""
        async with self._loading:
            cursor = self.cursors.value.get("instruments")
            if self._inventory is None or cursor != self._inventory[0]:
                try:
                    self._inventory = cursor, await self.history.instruments()
                except (OSError, sqlite3.Error):
                    logger.exception("Could not refresh instruments for Station %s", self.id)
        row = self.registration
        info = self._topic("station")
        name = info.get("name") if isinstance(info, dict) else None
        online = self.online
        status = self._topic("status") if online else None
        session = self._topic("session.info") if online else None
        activities = self._topic("session.instrument.activities") if online else None
        items = activities if isinstance(activities, list) else []
        return ListedStation(
            id=self.id,
            name=name if isinstance(name, str) and name else row.name,
            online=online,
            status=StationStatus(status) if isinstance(status, str) and status in StationStatus else None,
            session=SessionInfo.model_validate(session) if session else None,
            activities=[kind for item in items if isinstance(item, dict) and isinstance(kind := item.get("kind"), str)],
            instruments=self._inventory[1] if self._inventory else [],
            host=row.host,
            version=row.version,
            last_seen_at=row.last_seen_at,
        )


async def index_acquisitions(
    hub: HubDatabase, station_id: str, history: StationHistory, cursor: StreamCursor
) -> StreamCursor:
    """Index at most one page per poll. Advertise only the progress committed by the Hub."""
    after = await hub.read(hub.acquisitions.cursor, cursor.stream_id)
    if after < cursor.seq:
        rows = await history.changed_acquisitions(after)
        if rows:
            await hub.write(hub.acquisitions.index, station_id, cursor.stream_id, rows)
            after = rows[-1][0]
    return StreamCursor(stream_id=cursor.stream_id, seq=min(after, cursor.seq))


class LocalProxy:
    """Forward live requests to the private service and handle its server-side outbox."""

    def __init__(self, client: StationClient, url: str, outbox: StationOutbox) -> None:
        self.client = client
        self.outbox = outbox
        self._url = url.rstrip("/")
        self._service = urlsplit(url).netloc
        self._calls = ThreadPoolExecutor(max_workers=_CALLS_AT_ONCE, thread_name_prefix="vxl-server-call")

    @asynccontextmanager
    async def serve(self) -> AsyncGenerator[None]:
        transport = WebSocketTransport()
        with self.client.attach(self.request):
            tasks = [
                asyncio.create_task(self.client.feeds.state.follow(transport, f"{self._url}/feed/state")),
                asyncio.create_task(self.client.feeds.frames.follow(transport, f"{self._url}/feed/frames")),
            ]
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                self.outbox.close()
                self._calls.shutdown(wait=False, cancel_futures=True)

    async def request(self, operation: OperationRequest) -> OperationResponse:
        path = unquote(operation.target.partition("?")[0])
        if path in self.outbox.paths:
            return await operation.answer(self.outbox.app)
        if not path.startswith(f"/api/stations/{self.client.id}/"):
            return OperationResponse(
                status=404, headers={"content-type": "application/json"}, body='{"detail":"Not Found"}'
            )
        try:
            return await asyncio.get_running_loop().run_in_executor(self._calls, self._send, operation)
        except (http.client.HTTPException, OSError) as error:
            problem = ProblemDetails.unreachable(
                UplinkIssueCode.STATION_OFFLINE, "The station service does not answer.", path, error
            )
            return OperationResponse(
                status=problem.status,
                headers={"content-type": "application/problem+json"},
                body=problem.model_dump_json(exclude_none=True),
            )

    def _send(self, operation: OperationRequest) -> OperationResponse:
        connection = http.client.HTTPConnection(self._service, timeout=_TIMEOUT_S)
        body = operation.body.encode()
        try:
            connection.putrequest(operation.method, operation.target, skip_accept_encoding=True)
            for name, value in operation.headers.items():
                if name.lower() in PASSED_HEADERS:
                    connection.putheader(name, value)
            if body or operation.method in ("POST", "PUT", "PATCH"):
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body or None)
            answer = connection.getresponse()
            headers = {name.lower(): value for name, value in answer.getheaders() if name.lower() in PASSED_HEADERS}
            text = answer.read().decode(errors="replace")
            return OperationResponse(status=answer.status, headers=headers, body=text)
        finally:
            connection.close()


class Stations:
    """Own local readers and relays for known Stations, independent of uplink lifetimes."""

    def __init__(self, hub: HubReader, directory: Path, local: "StationComputer | None") -> None:
        self.hub = hub
        self.directory = directory
        self._clients: dict[str, StationClient] = {}
        self.local = None
        if local:
            row = HubStation(id=local.id, name=local.station.name, host="", version="", local=True, last_seen_at=None)
            self.local = self._client(row)

    def _client(self, row: HubStation) -> StationClient:
        if row.id in self._clients:
            self._clients[row.id].registration = row
        else:
            history = StationHistory(self.directory / row.id / RECORDS)
            self._clients[row.id] = StationClient(row, history)
        return self._clients[row.id]

    async def find(self, station_id: str) -> StationClient | None:
        if self.local and station_id == self.local.id:
            return self.local
        if not isinstance(self.hub, HubDatabase):
            return None
        if station_id not in self._clients:
            return (await self.listed()).get(station_id)
        if await self.hub.read(self.hub.stations.contains, station_id):
            return self._clients.get(station_id)
        return None

    async def get(self, station_id: str) -> StationClient:
        client = await self.find(station_id)
        if client is None:
            raise NotFoundError(f"This server has no station {station_id}.")
        return client

    async def listed(self) -> dict[str, StationClient]:
        """Local first, then remote Stations by name. A Hub replica has no directory."""
        current = {self.local.id: self.local} if self.local else {}
        if isinstance(self.hub, HubDatabase):
            for row in await self.hub.read(self.hub.stations.listed):
                current[row.id] = self._client(row)
        return current

    async def close(self) -> None:
        for client in self._clients.values():
            await client.close()
        self._clients.clear()

    async def _hub_records(self) -> dict[str, JsonValue]:
        """Group replication cursors by resource. A replica can receive related tables in different ticks."""
        if isinstance(self.hub, HubDatabase):
            cursors = await self.hub.cursors()
            source = cursors["samples"].stream_id
            positions = {table: cursor.seq for table, cursor in cursors.items()}
        else:
            source, positions = await self.hub.replicated()

        def revision(*tables: HubTable) -> str:
            # A maximum can hide a late page of a different table.
            return ".".join(str(positions[table]) for table in tables)

        return {
            "source": source,
            "people": revision("people", "person_merges"),
            "samples": revision("samples", "sample_parents"),
            "procedures": revision("procedures", "procedure_samples", "procedure_acquisitions"),
            "metadata_types": revision("types", "type_versions", "metadata_schemas", "station_procedure_types"),
            "folder_layouts": revision("folder_layouts"),
            "stores": revision("stores", "store_roots"),
        }

    async def _records(self, client: StationClient) -> dict[str, JsonValue]:
        previous = client.acquisitions
        cursors, current = await client.history.feed_records(previous)
        await client.cursors.set(cursors)
        records: dict[str, JsonValue] = {table: value.seq for table, value in cursors.items()}
        if current:
            if isinstance(self.hub, HubDatabase) and (not previous or previous.cursor != current.cursor):
                indexed = await index_acquisitions(self.hub, client.id, client.history, current.cursor)
                if indexed != current.cursor:
                    # The latest row is ahead of the committed page. Publish only the indexed position.
                    current = AcquisitionChanges(indexed, indexed.seq)
            records["source"] = current.cursor.stream_id
            records["acquisitions"] = current.cursor.seq
            records["acquisition_list"] = current.list_seq
        client.acquisitions = current
        return records

    async def _refresh(self, client: StationClient, feed: FeedPublisher) -> None:
        """Keep cursor notifications independent of browser summaries and retry failures next tick."""
        topic = f"stations.{client.id}"
        changes: dict[str, JsonValue] = {}
        try:
            changes[f"{topic}.records"] = await self._records(client)
            progress = client.acquisitions.progress if client.acquisitions else None
            changes[f"{topic}.acquisition_progress"] = progress.model_dump(mode="json") if progress else None
        except Exception:
            logger.exception("Could not synchronize records for Station %s", client.id)
        try:
            summary = await client.summary()
            changes[topic] = summary.model_dump(mode="json")
        except Exception:
            logger.exception("Could not read the summary for Station %s", client.id)
        if self._clients.get(client.id) is client:
            _publish(feed, changes)

    async def _retire(self, client: StationClient, refresh: asyncio.Task[None] | None) -> None:
        try:
            if refresh:
                refresh.cancel()
                await asyncio.gather(refresh, return_exceptions=True)
        finally:
            try:
                await client.close()
            except Exception:
                logger.exception("Could not close Station %s", client.id)

    async def synchronize(self, feed: FeedPublisher, *, every_s: float = 1.0) -> None:
        """Poll each local file or replica at most once per tick. Slow Stations skip ticks independently."""
        pending: dict[str, asyncio.Task[None]] = {}
        published: int | None = None
        async with asyncio.TaskGroup() as tasks:
            while True:
                try:
                    known = await self.listed()
                    for removed in self._clients.keys() - known.keys():
                        client = self._clients.pop(removed)
                        tasks.create_task(self._retire(client, pending.pop(removed, None)))
                        topic = f"stations.{removed}"
                        _publish(feed, {topic: None, f"{topic}.records": None, f"{topic}.acquisition_progress": None})
                    for station_id, client in known.items():
                        if station_id not in pending or pending[station_id].done():
                            pending[station_id] = tasks.create_task(self._refresh(client, feed))
                    revision = self.hub.changes.value
                    if published != revision:
                        _publish(feed, {"hub.records": await self._hub_records()})
                        published = revision
                except Exception:
                    logger.exception("Could not synchronize the Station directory")
                await asyncio.sleep(every_s)


def _publish(feed: FeedPublisher, updates: dict[str, JsonValue]) -> None:
    current = feed.state.snapshot().topics
    try:
        feed.publish({topic: value for topic, value in updates.items() if current.get(topic) != value})
    except Exception:
        logger.exception("Could not publish changes for %s", list(updates))
