"""The listener that serves an ASGI app inside the running event loop."""

import asyncio
import contextlib
import logging
import socket
from collections.abc import Generator
from types import TracebackType
from typing import Any, Self

import uvicorn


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
            lifespan="off",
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


__all__ = ["Listener"]
