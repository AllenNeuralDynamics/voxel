"""Coordinate resource use between instrument operations and long-running activities."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Hashable, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from contextvars import ContextVar

from pydantic import BaseModel
from vxlib.reactivity import Cell, Readable

type Resource = Hashable
"""Something an operation or an activity requires: a device id, or any hashable value that identifies a resource."""

type Restart = Callable[[], AbstractAsyncContextManager[None]]
"""Returns a context manager that ends an activity on entry and starts a new one on a clean exit."""

type Stop = Callable[[], Awaitable[None]]
"""Stops the work of an activity, such as its devices."""


class ActivityBusyError(Exception):
    """An activity conflicts with another activity, or an operation conflicts with an activity that cannot restart."""


class ActivityInfo(BaseModel, frozen=True):
    """The public state of a running activity, such as its kind and progress. Subclass it to add fields."""

    kind: str


class Activity:
    """A running activity, created by :meth:`ActivityScheduler.start`."""

    def __init__(
        self,
        info: ActivityInfo,
        requires: frozenset[Resource],
        changed: Callable[[], Awaitable[None]],
        ended: Callable[["Activity"], Awaitable[None]],
    ) -> None:
        self._info = info
        self._requires = requires
        self._changed = changed
        self._ended = ended

    @property
    def info(self) -> ActivityInfo:
        return self._info

    @property
    def requires(self) -> frozenset[Resource]:
        return self._requires

    async def update(self, info: ActivityInfo) -> None:
        """Replace the activity's public state, for example to report progress."""
        self._info = info
        await self._changed()

    async def end(self) -> None:
        """Release the reservation after the work has stopped. Safe to call again during cleanup."""
        await self._ended(self)


_operations: ContextVar[frozenset[object]] = ContextVar("operations", default=frozenset())
"""The operations the current context is running inside."""


class ActivityScheduler:
    """Serialize outer operations and reserve resources for the lifetime of each registered activity.

    Each resource in ``covers`` also reserves its directly listed resources. For example, reserving a hub
    can reserve all its axes while operations on individual axes can request them separately."""

    def __init__(self, covers: Mapping[Resource, Collection[Resource]] | None = None) -> None:
        self._covers = covers or {}
        self._lock = asyncio.Lock()
        self._operation: object | None = None
        self._running: dict[Activity, tuple[Stop, Restart | None]] = {}
        self._activities = Cell[tuple[ActivityInfo, ...]](())
        self._name = Cell[str | None](None)

    @property
    def operation(self) -> Readable[str | None]:
        """What the operation that runs now is doing, or ``None``. An operation inside another keeps the outer name."""
        return self._name

    @property
    def activities(self) -> Readable[tuple[ActivityInfo, ...]]:
        """The public state of each running activity."""
        return self._activities

    @asynccontextmanager
    async def run(self, name: str, requires: Collection[Resource], *, restart: bool = True) -> AsyncGenerator[None]:
        """Publish ``name`` while the block runs. Nested operations keep the outer name and check their own resources.

        A conflicting activity without a restart callback raises :class:`ActivityBusyError` before entry.
        For restartable conflicts, run the block inside each activity's restart context. Pass ``restart=False``
        to leave those activities running during the operation."""
        if self._operation in _operations.get():
            async with self._cleared(name, requires, restart=restart):
                yield
            return
        async with self._lock:
            self._operation = object()
            token = _operations.set(_operations.get() | {self._operation})
            try:
                await self._name.set(name)
                async with self._cleared(name, requires, restart=restart):
                    yield
            finally:
                try:
                    await self._name.set(None)  # still inside the operation: a subscriber that runs one does not wait
                finally:
                    _operations.reset(token)
                    self._operation = None

    async def start(
        self, info: ActivityInfo, requires: Collection[Resource], *, stop: Stop, restart: Restart | None = None
    ) -> Activity:
        """Reserve resources and publish the activity's initial state. The caller starts and owns the work.

        Raises :class:`ActivityBusyError` if another activity holds any requested resource. Supply ``stop`` for
        scheduler shutdown and, if interruptions are supported, a ``restart`` context for conflicting operations."""
        required = self._spread(requires)
        for other in self._running:
            if required & other.requires:
                raise ActivityBusyError(f"Unable to start {info.kind} while {other.info.kind} is running.")

        async def ended(activity: Activity) -> None:
            if activity in self._running:
                del self._running[activity]
                await self._publish()

        activity = Activity(info, required, self._publish, ended)
        self._running[activity] = (stop, restart)
        await self._publish()
        return activity

    async def stop_all(self) -> None:
        """Stop and end every running activity. Each one is stopped even when another fails; raises every failure
        together."""
        failures: list[Exception] = []
        for activity, (stop, _) in list(self._running.items()):
            try:
                await stop()
            except Exception as error:
                failures.append(error)
            finally:
                await activity.end()
        if failures:
            raise ExceptionGroup("Not every activity stopped cleanly", failures)

    def _spread(self, resources: Collection[Resource]) -> frozenset[Resource]:
        """Return ``resources`` together with every resource they cover."""
        return frozenset(resources).union(*(self._covers.get(resource, ()) for resource in resources))

    @asynccontextmanager
    async def _cleared(self, name: str, requires: Collection[Resource], *, restart: bool) -> AsyncGenerator[None]:
        required = self._spread(requires)
        restarts: list[Restart] = []
        for activity, (_, restarter) in self._running.items():
            if activity.requires & required:
                if restarter is None:
                    raise ActivityBusyError(
                        f"{name[:1].upper()}{name[1:]} is not possible while {activity.info.kind} is running."
                    )
                if restart:
                    restarts.append(restarter)
        async with AsyncExitStack() as stack:
            for restarter in restarts:
                await stack.enter_async_context(restarter())
            yield

    async def _publish(self) -> None:
        await self._activities.set(tuple(activity.info for activity in self._running))


__all__ = ["Activity", "ActivityBusyError", "ActivityInfo", "ActivityScheduler", "Resource", "Restart", "Stop"]
