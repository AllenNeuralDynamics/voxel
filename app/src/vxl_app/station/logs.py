"""Capture Station logging on a worker thread and notify readers after each stored line."""

import asyncio
import datetime as dt
import logging
import logging.handlers
import queue
import sys
import threading
import traceback
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from typing import Any

from vxlib.issues import ErrorInfo, error_chain
from vxlib.lifecycle import Teardown

from vxl_app.station.db import LogEntry, Logs, NewLogEntry

_MAX_MESSAGE_CHARS = 32_768


_MAX_TRACEBACK_CHARS = 131_072


def _entry(record: logging.LogRecord) -> NewLogEntry:
    """The line of a Python log record: its message and its error, each cut to a bounded length."""
    cause: tuple[ErrorInfo, ...] = ()
    detail: str | None = None
    if isinstance(record.exc_info, tuple) and (error := record.exc_info[1]) is not None:
        cause = error_chain(error)
        detail = "".join(traceback.format_exception(error))
        if len(detail) > _MAX_TRACEBACK_CHARS:
            detail = detail[:_MAX_TRACEBACK_CHARS] + "\n[The traceback is cut here.]"
    node_id = getattr(record, "node_id", None)
    return NewLogEntry(
        emitted_at=dt.datetime.fromtimestamp(record.created, dt.UTC),
        level=record.levelno,
        logger=record.name,
        message=record.getMessage()[:_MAX_MESSAGE_CHARS],
        node_id=node_id if isinstance(node_id, str) and node_id else None,
        cause=cause,
        detail=detail,
    )


type LogListener = Callable[[LogEntry], None]


@dataclass
class _Dropped:
    """The lines that did not fit in the queue since the first one: 1 warning in the log takes their place."""

    count: int = 1


@dataclass(frozen=True)
class _Mark:
    """Asks for the place of the newest line, once every line queued before it is stored."""

    stored: asyncio.Future[int]


type _Queued = NewLogEntry | _Dropped | _Mark


class _Catcher(logging.Handler):
    """Makes each log record a :class:`NewLogEntry` on the thread that logs it, and offers it to the journal."""

    def __init__(self, offer: Callable[[NewLogEntry], None], level: int) -> None:
        super().__init__(level)
        self._offer = offer

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._offer(_entry(record))
        except Exception:
            self.handleError(record)


class _Writer(logging.handlers.QueueListener):
    """Stores the queued items 1 at a time, in order, on a thread of its own."""

    def __init__(self, lines: queue.SimpleQueue[_Queued], store: Callable[[_Queued], None]) -> None:
        super().__init__(lines)
        self._store = store

    def handle(self, record: Any) -> None:  # an item of the queue, not only a log record
        self._store(record)


class LogJournal:
    """Catches each line that the root logger logs while :meth:`capture` runs, and stores it in ``logs`` on a thread of
    its own, so the code that logs never waits for the disk. When ``queue_size`` lines wait already, a new line is
    dropped, and 1 warning in its place says how many were dropped. Listeners get each line once it is stored. A line
    that cannot be stored is written to stderr, and each later :meth:`mark` raises."""

    def __init__(self, logs: Logs, *, queue_size: int = 2048) -> None:
        self._logs = logs
        self._queue_size = queue_size
        self._lines = queue.SimpleQueue[_Queued]()
        self._lock = threading.Lock()  # the threads that log change _waiting and _dropped
        self._waiting = 0
        self._dropped: _Dropped | None = None
        self._writer: _Writer | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._listeners: set[LogListener] = set()
        self._failure: Exception | None = None

    @asynccontextmanager
    async def capture(self, *, level: int = logging.DEBUG) -> AsyncGenerator[None]:
        """Catch the lines of the root logger at ``level`` or above inside the block. Leaving it stores every line that
        it caught."""
        if self._writer is not None:
            raise RuntimeError("The log journal catches lines already.")
        self._loop = asyncio.get_running_loop()
        self._failure = None
        writer = self._writer = _Writer(self._lines, self._store)
        writer.start()
        catcher = _Catcher(self._offer, level)
        logging.getLogger().addHandler(catcher)
        try:
            yield
        finally:
            logging.getLogger().removeHandler(catcher)
            await asyncio.to_thread(writer.stop)
            self._writer = None

    def subscribe(self, listener: LogListener) -> Teardown:
        """Call ``listener`` with each line once it is stored. Give back the call that stops it."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    async def mark(self) -> int:
        """Wait until every line caught so far is stored, and give the place of the newest line."""
        if self._writer is None:
            return await self._logs.last_stored()
        stored = asyncio.get_running_loop().create_future()
        with self._lock:
            self._dropped = None  # lines dropped after the mark get a warning after it
            self._lines.put(_Mark(stored))
        return await stored

    def _offer(self, line: NewLogEntry) -> None:
        """On the thread that logs: queue the line, or count it as dropped."""
        with self._lock:
            if self._waiting < self._queue_size:
                self._waiting += 1
                self._lines.put(line)
            elif self._dropped is not None:
                self._dropped.count += 1
            else:
                self._dropped = _Dropped()
                self._lines.put(self._dropped)

    def _store(self, item: _Queued) -> None:
        """On the writer's thread: store 1 queued item."""
        if isinstance(item, _Mark):
            self._call(_answer, item.stored, None if self._failure is not None else self._logs.last())
            return
        if isinstance(item, _Dropped):
            with self._lock:
                if self._dropped is item:
                    self._dropped = None
                count = item.count
            line = NewLogEntry(
                emitted_at=dt.datetime.now(tz=dt.UTC),
                level=logging.WARNING,
                logger=__name__,
                message=f"Dropped {count} log line(s): the queue was full.",
                attributes={"dropped_count": count},
            )
        else:
            with self._lock:
                self._waiting -= 1
            line = item
        try:
            entry = self._logs.add(line)
        except Exception as error:
            self._failure = error
            sys.stderr.write(f"A log line could not be stored: {error!r}\n")  # not to the log: it would come back here
            return
        self._call(self._publish, entry)

    def _call[*A](self, call: Callable[[*A], None], *args: *A) -> None:
        """Run ``call`` on the event loop of the capture."""
        if self._loop is not None:
            with suppress(RuntimeError):  # the loop closed
                self._loop.call_soon_threadsafe(call, *args)

    def _publish(self, entry: LogEntry) -> None:
        for listener in tuple(self._listeners):
            try:
                listener(entry)
            except Exception as error:
                sys.stderr.write(f"A log listener failed: {error!r}\n")


def _answer(stored: asyncio.Future[int], seq: int | None) -> None:
    """Give a :class:`_Mark` its place; ``None`` when an earlier line could not be stored."""
    if stored.done():
        return
    if seq is None:
        stored.set_exception(RuntimeError("An earlier line of the log could not be stored."))
    else:
        stored.set_result(seq)
