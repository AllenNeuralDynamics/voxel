"""Focused helpers for scheduling asyncio work."""

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from contextlib import suppress
from typing import Any, cast

_log = logging.getLogger(__name__)
_background_tasks: set[asyncio.Task[Any]] = set()


def spawn[T](
    coro: Coroutine[Any, Any, T],
    *,
    name: str | None = None,
    log: logging.Logger | None = None,
    timeout: float | None = None,
) -> asyncio.Task[T]:
    """Keep a strong reference until the task completes, even if the caller discards it. Failures are
    logged on completion and remain available to a caller awaiting the task. The optional timeout is in seconds."""
    logger = log or _log

    async def _with_timeout() -> T:
        async with asyncio.timeout(timeout):
            return await coro

    def handle_completion(task: asyncio.Task[T]) -> None:
        _background_tasks.discard(task)
        if task.cancelled():
            return
        if exc := task.exception():
            if isinstance(exc, TimeoutError):
                logger.warning("Background task %s timed out after %ss", task.get_name(), timeout)
            else:
                logger.error("Background task %s failed", task.get_name(), exc_info=exc)

    wrapped = _with_timeout() if timeout is not None else coro
    task = asyncio.create_task(wrapped, name=name)
    _background_tasks.add(task)
    task.add_done_callback(handle_completion)
    return task


async def gather_all[T](*calls: Awaitable[T], message: str) -> list[T]:
    """Wait for every call to end, even when some fail, and give back their results in order. Raise 1
    ``BaseExceptionGroup`` titled ``message`` with every failure. Unlike ``asyncio.TaskGroup``, a failure does not
    cancel the other calls, so no call is left half done."""
    results = await asyncio.gather(*calls, return_exceptions=True)
    if errors := [result for result in results if isinstance(result, BaseException)]:
        raise BaseExceptionGroup(message, errors)
    return cast("list[T]", results)


async def gather_in_order(steps: Iterable[tuple[Iterable[Awaitable[object]], str]], message: str) -> None:
    """Gather each step's calls with :func:`gather_all`, 1 step after the other; each pair is the calls and the step's
    title. Every step runs even when one fails. Raise 1 ``BaseExceptionGroup`` titled ``message`` with each failed
    step's group."""
    failures: list[BaseException] = []
    for calls, title in steps:
        try:
            await gather_all(*calls, message=title)
        except BaseExceptionGroup as group:
            failures.append(group)
    if failures:
        raise BaseExceptionGroup(message, failures)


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
                    _log.exception("Coalescer drain failed")
        except asyncio.CancelledError:
            return


__all__ = ["Coalescer", "Drain", "gather_all", "gather_in_order", "spawn"]
