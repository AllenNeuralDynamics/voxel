"""The interface every transport keeps.

Every transport keeps these promises:

- Messages arrive whole and in order.
- A send fails while the connection is closed. Nothing waits in a queue.
- A slow reader makes the sender wait. Nothing is dropped. ("Newest frame wins" is the flows' job, never a transport's.)
- The transport finds a dead peer.
- A close carries a reason, as ``ConnectionClosedError.reason``.
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable

from starlette.routing import BaseRoute


class ConnectionClosedError(Exception):
    """The connection is closed. ``reason`` is the text the closing side gave, or empty."""

    def __init__(self, reason: str = "", *, code: int | None = None) -> None:
        super().__init__(reason or "connection closed")
        self.reason = reason
        self.code = code


class Connection(ABC):
    """1 open connection between 2 processes, whichever side dialed."""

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


class Transport(ABC):
    """Makes connections: dials an address, or serves a path for dialers."""

    @abstractmethod
    async def connect(self, address: str) -> Connection:
        """Dial ``address``. Raises OSError when nothing answers there."""

    @abstractmethod
    def serve(self, path: str, handler: Handler) -> list[BaseRoute]:
        """The routes that take dialers at ``path`` and give each connection to ``handler``."""
