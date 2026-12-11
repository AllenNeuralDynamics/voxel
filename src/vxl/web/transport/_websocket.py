"""WebSocket: the only file that imports websockets or starlette.websockets."""

import contextlib

from starlette.routing import BaseRoute, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as dial
from websockets.exceptions import ConnectionClosed as _Closed
from websockets.exceptions import InvalidStatus

from ._base import Connection, ConnectionClosedError, Handler, Transport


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

    def __init__(self, socket: WebSocket) -> None:
        self._socket = socket
        self._closed: ConnectionClosedError | None = None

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

    async def connect(self, address: str) -> Connection:
        url = "ws" + address.removeprefix("http") if address.startswith("http") else address
        try:
            return _Dialed(await dial(url, max_size=None, compression=None))
        except InvalidStatus as refused:  # nothing serves the path: the same error as a closed port
            raise ConnectionRefusedError(f"{address} answered {refused.response.status_code}") from None

    def serve(self, path: str, handler: Handler) -> list[BaseRoute]:
        async def endpoint(socket: WebSocket) -> None:
            await socket.accept()
            connection = _Served(socket)
            try:
                await handler(connection)
            finally:
                await connection.close()

        return [WebSocketRoute(path, endpoint)]
