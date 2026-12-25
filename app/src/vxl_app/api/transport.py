"""How 2 Voxel programs connect, behind 1 interface so WebSocket can be replaced later, and the listener that serves
an app inside the running event loop."""

import asyncio
import contextlib
import logging
import socket
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Generator, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self
from urllib.parse import urlsplit

import uvicorn
from starlette.responses import Response
from starlette.routing import BaseRoute, WebSocketRoute, compile_path
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as dial
from websockets.exceptions import ConnectionClosed as _Closed
from websockets.exceptions import InvalidStatus

if TYPE_CHECKING:
    import re


class ConnectionClosedError(Exception):
    """The connection is closed. ``reason`` is the text the closing side gave, or empty."""

    def __init__(self, reason: str = "", *, code: int | None = None) -> None:
        super().__init__(reason or "connection closed")
        self.reason = reason
        self.code = code


@dataclass(frozen=True)
class Caller:
    """Who dialed a served path: the values of the path's parameters, and the token it gave (``Authorization:
    Bearer``)."""

    path_params: Mapping[str, str] = field(default_factory=dict)
    token: str | None = None


class Connection(ABC):
    """1 open connection between 2 processes, whichever side dialed. On the served side, ``caller`` says who dialed;
    on the dialing side it is empty."""

    caller: Caller = Caller()

    @abstractmethod
    async def send(self, data: str | bytes) -> None:
        """Send 1 message. Raises ConnectionClosedError when the connection is closed."""

    @abstractmethod
    async def receive(self) -> str | bytes:
        """The next message. Raises ConnectionClosedError when the connection closes."""

    @abstractmethod
    async def close(self, reason: str = "", *, code: int = 1000) -> None:
        """Close the connection and give the peer ``reason``. Closing twice does nothing."""

    async def __aiter__(self) -> AsyncIterator[str | bytes]:
        """Each message until the connection closes."""
        try:
            while True:
                yield await self.receive()
        except ConnectionClosedError:
            return


type Handler = Callable[[Connection], Awaitable[None]]
"""Serves 1 connection a dialer opened. When it returns, the transport closes the connection."""


type Admit = Callable[[Caller], Awaitable[bool]]
"""Decides whether a dialer may open a connection, before it opens. A dialer that may not gets ``401``."""


class Transport(ABC):
    """Makes connections: dials an address, or serves a path for dialers."""

    @abstractmethod
    async def connect(self, address: str, *, token: str | None = None) -> Connection:
        """Dial ``address``, with ``token`` as the caller's token when given. Raises OSError when nothing answers there,
        or when the path refuses the caller."""

    @abstractmethod
    def serve(self, path: str, handler: Handler, *, admit: Admit | None = None) -> list[BaseRoute]:
        """The routes that take dialers at ``path`` and give each connection to ``handler``. ``path`` may hold
        parameters, such as ``/stations/{station_id}``. With ``admit``, a dialer that it refuses gets ``401`` and no
        connection."""


class _Pipe:
    """What the 2 ends of 1 connection share: a bounded queue each way, and how it closed."""

    def __init__(self) -> None:
        self.queues: tuple[asyncio.Queue[str | bytes], ...] = (asyncio.Queue(16), asyncio.Queue(16))  # like buffers
        self.closed: ConnectionClosedError | None = None
        self.gone = asyncio.Event()


class _MemoryConnection(Connection):
    def __init__(self, pipe: _Pipe, side: int, caller: Caller | None = None) -> None:
        self._pipe = pipe
        if caller is not None:
            self.caller = caller
        self._inbox, self._outbox = pipe.queues[side], pipe.queues[1 - side]

    async def send(self, data: str | bytes) -> None:
        if self._pipe.closed:
            raise self._pipe.closed
        await self._until_gone(self._outbox.put(data))

    async def receive(self) -> str | bytes:
        if not self._inbox.empty():
            return self._inbox.get_nowait()
        if self._pipe.closed:
            raise self._pipe.closed
        return await self._until_gone(self._inbox.get())

    async def close(self, reason: str = "", *, code: int = 1000) -> None:
        if self._pipe.closed is None:
            self._pipe.closed = ConnectionClosedError(reason, code=code)
            self._pipe.gone.set()

    async def _until_gone[T](self, waiting: Coroutine[Any, Any, T]) -> T:
        """What ``waiting`` gives, or ConnectionClosedError when the connection closes first."""
        task = asyncio.ensure_future(waiting)
        gone = asyncio.ensure_future(self._pipe.gone.wait())
        await asyncio.wait({task, gone}, return_when=asyncio.FIRST_COMPLETED)
        gone.cancel()
        if task.done():
            return task.result()
        task.cancel()
        raise self._pipe.closed or ConnectionClosedError()


class MemoryTransport(Transport):
    """Connects to paths served on the same instance: ``connect("memory:/path")``, or any address with that path,
    such as ``http://hub-host:8000/path``: it uses only the path."""

    def __init__(self) -> None:
        self._served: list[tuple[re.Pattern[str], Handler, Admit | None]] = []
        self._tasks: set[asyncio.Task[None]] = set()

    async def connect(self, address: str, *, token: str | None = None) -> Connection:
        path = urlsplit(address).path
        served = next(
            ((entry, found) for entry in reversed(self._served) if (found := entry[0].fullmatch(path))), None
        )  # a path served again replaces the earlier one
        if served is None:
            raise ConnectionRefusedError(f"nothing serves {address}")
        (_, handler, admit), found = served
        caller = Caller(found.groupdict(), token)
        if admit is not None and not await admit(caller):
            raise ConnectionRefusedError(f"{address} answered 401")
        pipe = _Pipe()
        end = _MemoryConnection(pipe, 1, caller)

        async def run() -> None:
            try:
                await handler(end)
            finally:
                await end.close()

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return _MemoryConnection(pipe, 0)

    def serve(self, path: str, handler: Handler, *, admit: Admit | None = None) -> list[BaseRoute]:
        self._served.append((compile_path(path)[0], handler, admit))
        return []


class _Dialed(Connection):
    """The side that dialed: a websockets client."""

    def __init__(self, socket: ClientConnection) -> None:
        self._socket = socket

    async def send(self, data: str | bytes) -> None:
        try:
            await self._socket.send(data)
        except _Closed as closed:
            raise _reason(closed) from None

    async def receive(self) -> str | bytes:
        try:
            return await self._socket.recv()
        except _Closed as closed:
            raise _reason(closed) from None

    async def close(self, reason: str = "", *, code: int = 1000) -> None:
        await self._socket.close(code, reason)


class _Served(Connection):
    """The side that was dialed: a Starlette socket."""

    def __init__(self, socket: WebSocket, caller: Caller) -> None:
        self._socket = socket
        self._closed: ConnectionClosedError | None = None
        self.caller = caller

    async def send(self, data: str | bytes) -> None:
        if self._closed:
            raise self._closed
        try:
            await (self._socket.send_text(data) if isinstance(data, str) else self._socket.send_bytes(data))
        except (WebSocketDisconnect, RuntimeError) as error:
            raise self._gone(error) from None

    async def receive(self) -> str | bytes:
        if self._closed:
            raise self._closed
        message = await self._socket.receive()
        if message["type"] == "websocket.disconnect":
            self._closed = ConnectionClosedError(message.get("reason") or "", code=message.get("code"))
            raise self._closed
        return message["text"] if message.get("text") is not None else message["bytes"]

    async def close(self, reason: str = "", *, code: int = 1000) -> None:
        if self._closed is None:
            self._closed = ConnectionClosedError(reason, code=code)
        if self._socket.application_state == WebSocketState.CONNECTED:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):  # the peer already left
                await self._socket.close(code, reason)

    def _gone(self, error: Exception) -> ConnectionClosedError:
        if self._closed is None:
            code = getattr(error, "code", None)
            self._closed = ConnectionClosedError(getattr(error, "reason", "") or "", code=code)
        return self._closed


def _reason(closed: _Closed) -> ConnectionClosedError:
    frame = closed.rcvd or closed.sent
    return ConnectionClosedError(frame.reason if frame else "", code=frame.code if frame else None)


class WebSocketTransport(Transport):
    """``http://`` and ``https://`` addresses. Pings find a dead peer (websockets: every 20 s, 20 s to answer)."""

    async def connect(self, address: str, *, token: str | None = None) -> Connection:
        url = "ws" + address.removeprefix("http") if address.startswith("http") else address
        headers = {"Authorization": f"Bearer {token}"} if token else None
        try:
            return _Dialed(await dial(url, max_size=None, compression=None, additional_headers=headers))
        except InvalidStatus as refused:  # nothing serves the path: the same error as a closed port
            raise ConnectionRefusedError(f"{address} answered {refused.response.status_code}") from None

    def serve(self, path: str, handler: Handler, *, admit: Admit | None = None) -> list[BaseRoute]:
        async def endpoint(socket: WebSocket) -> None:
            caller = _caller(socket)
            if admit is not None and not await admit(caller):
                await socket.send_denial_response(Response(status_code=401))
                return
            await socket.accept()
            connection = _Served(socket, caller)
            try:
                await handler(connection)
            finally:
                await connection.close()

        return [WebSocketRoute(path, endpoint)]


def _caller(socket: WebSocket) -> Caller:
    scheme, _, token = socket.headers.get("authorization", "").partition(" ")
    return Caller(dict(socket.path_params), token.strip() or None if scheme.lower() == "bearer" else None)


class _EmbeddedServer(uvicorn.Server):
    """A uvicorn server that leaves signals to the program around it."""

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None]:
        yield


class Listener:
    """Serves an ASGI app on 1 address inside the running event loop, from ``async with`` until its end. ``port`` 0
    takes a free port; :attr:`port` gives the port in use. Entering raises :class:`OSError` when the address is
    taken."""

    def __init__(self, app: Any, *, host: str = "127.0.0.1", port: int = 0) -> None:
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_config=None,
            log_level="warning",
            access_log=False,  # a line for each request would fill the station's log
            lifespan="on",
            ws_max_size=2**31 - 1,
            ws_per_message_deflate=False,  # frames are compressed already
            timeout_graceful_shutdown=2,
        )
        self._server = _EmbeddedServer(config)
        logging.getLogger("uvicorn.error").addFilter(self._not_a_refusal)  # the same function: added 1 time
        self._task: asyncio.Task[None] | None = None
        self.host = host
        self.port = port

    @staticmethod
    def _not_a_refusal(record: logging.LogRecord) -> bool:
        """Whether a log line of uvicorn is not its false error after a refused socket: uvicorn 0.52 logs that error
        when an app answers a socket with an HTTP status (``send_denial_response``), and still sends the status."""
        return record.getMessage() != "ASGI callable returned without completing handshake."

    async def __aenter__(self) -> Self:
        listening = socket.create_server((self.host, self.port), backlog=2048)  # here, so that a taken port raises
        self.port = listening.getsockname()[1]
        self._task = asyncio.create_task(self._server.serve(sockets=[listening]))
        while not self._server.started:
            if self._task.done():
                await self._task  # raises why it did not start
                raise RuntimeError(f"cannot listen on {self.host}:{self.port}")
            await asyncio.sleep(0.005)
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self._server.should_exit = True
        if self._task is not None:
            await self._task


__all__ = [
    "Admit",
    "Caller",
    "Connection",
    "ConnectionClosedError",
    "Handler",
    "Listener",
    "MemoryTransport",
    "Transport",
    "WebSocketTransport",
]
