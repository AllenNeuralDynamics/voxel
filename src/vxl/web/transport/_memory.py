"""A transport inside 1 process, for tests."""

import asyncio
from collections.abc import Coroutine
from typing import Any

from starlette.routing import BaseRoute

from ._base import Connection, ConnectionClosedError, Handler, Transport


class _Pipe:
    """What the 2 ends of 1 connection share: a bounded queue each way, and how it closed."""

    def __init__(self) -> None:
        self.queues: tuple[asyncio.Queue[str | bytes], ...] = (asyncio.Queue(16), asyncio.Queue(16))  # like buffers
        self.closed: ConnectionClosedError | None = None
        self.gone = asyncio.Event()


class _MemoryConnection(Connection):
    def __init__(self, pipe: _Pipe, side: int) -> None:
        self._pipe = pipe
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
    """Connects to paths served on the same instance: ``connect("memory:/path")``."""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    async def connect(self, address: str) -> Connection:
        handler = self._handlers.get(address.removeprefix("memory:"))
        if handler is None:
            raise ConnectionRefusedError(f"nothing serves {address}")
        pipe = _Pipe()
        served = _MemoryConnection(pipe, 1)

        async def run() -> None:
            try:
                await handler(served)
            finally:
                await served.close()

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return _MemoryConnection(pipe, 0)

    def serve(self, path: str, handler: Handler) -> list[BaseRoute]:
        self._handlers[path] = handler
        return []
