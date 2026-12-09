"""Coalesce pending updates for one asynchronous delivery task."""

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress

log = logging.getLogger(__name__)

type Drain[T] = Callable[[T], Awaitable[None] | None]


class Coalescer[T]:
    """Call :meth:`update` on the running event loop. While the drain is busy, the latest pending value
    replaces its predecessor. Supply a reducer to combine pending updates, for example
    ``lambda previous, patch: previous | patch`` for partial dictionaries.

    Only pending values are combined. Once delivery starts, later updates form the next batch.
    A drain exception is logged and delivery continues."""

    def __init__(
        self,
        drain: Drain[T],
        *,
        reducer: Callable[[T, T], T] | None = None,
    ) -> None:
        self._drain = drain
        self._reducer = reducer
        self._value: T | None = None
        self._event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    def update(self, value: T) -> None:
        """Start delivery on demand. The reducer runs in the caller. Updates after close raise RuntimeError."""
        if self._closed:
            raise RuntimeError("Coalescer is closed")
        if self._reducer is not None and self._value is not None:
            self._value = self._reducer(self._value, value)
        else:
            self._value = value
        self._event.set()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    def cancel(self) -> None:
        """Discard pending updates and request cancellation of the current drain. A later update starts a new task."""
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
        self._value = None
        self._event.clear()

    async def close(self) -> None:
        """Permanently reject updates, discard pending work, and await cancellation of the current delivery task."""
        self._closed = True
        task, self._task = self._task, None
        self._value = None
        self._event.clear()
        if task is None:
            return
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    async def _run(self) -> None:
        try:
            while True:
                await self._event.wait()
                self._event.clear()
                if self._value is None:
                    continue
                value, self._value = self._value, None
                try:
                    result = self._drain(value)
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    log.exception("Coalescer drain failed")
        except asyncio.CancelledError:
            return
