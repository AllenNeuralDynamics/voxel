"""Reactive state and events for synchronous and asynchronous subscribers."""

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast, final, overload

from vxlib.asyncio import spawn
from vxlib.lifecycle import Teardown

log = logging.getLogger(__name__)

type Listener[T] = Callable[[T], Awaitable[None] | None]


@final
class _UnsetType:
    __slots__ = ()


_UNSET = _UnsetType()


class Subscribable[T]:
    def __init__(self) -> None:
        self._subs: list[Listener[T]] = []

    def subscribe(self, cb: Listener[T]) -> Teardown:
        """Receive future emissions in registration order. Read a source's current value separately when needed.
        Delivery awaits each listener and logs individual listener errors before continuing."""
        self._subs.append(cb)
        return lambda: self._unsubscribe(cb)

    async def _notify(self, value: T) -> None:
        for cb in list(self._subs):
            try:
                result = cb(value)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                log.exception("Error in %s subscriber", type(self).__name__)

    def _unsubscribe(self, cb: Listener[T]) -> None:
        with contextlib.suppress(ValueError):
            self._subs.remove(cb)

    @property
    def subs(self) -> int:
        return len(self._subs)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(subs={len(self._subs)})"


class Emitter[T](Subscribable[T]):
    """Deliver each event to current subscribers, including repeated equal values."""

    async def emit(self, value: T) -> None:
        await self._notify(value)


class Readable[T](Protocol):
    """A subscribable that also carries a current value."""

    @property
    def value(self) -> T: ...

    def subscribe(self, cb: Listener[T]) -> Teardown: ...


class ReadableView[T]:
    """Read-only runtime view over a readable source."""

    def __init__(self, source: Readable[T]) -> None:
        self._source = source

    @property
    def value(self) -> T:
        """Current source value."""
        return self._source.value

    def subscribe(self, cb: Listener[T]) -> Teardown:
        """Register ``cb`` on the source and return an unsubscribe callable."""
        return self._source.subscribe(cb)

    def __repr__(self) -> str:
        return f"ReadableView({self._source!r})"


class Cell[T](Subscribable[T]):
    """Hold the current value. Setting an unequal value updates it before subscribers are called.
    Mutating the stored object in place bypasses change notification."""

    def __init__(self, initial: T) -> None:
        super().__init__()
        self._value = initial

    @property
    def value(self) -> T:
        return self._value

    async def set(self, new: T) -> None:
        """Update the value. Emits to subscribers only if ``new != current``."""
        if new != self._value:
            self._value = new
            await self._notify(new)

    def __repr__(self) -> str:
        return f"Cell({self._value!r}, subs={len(self._subs)})"


class _Computed[T](Subscribable[T]):
    """Shared storage, refresh, and subscription lifecycle for computed values."""

    def __init__(self, *triggers: Subscribable[Any] | Readable[Any], initial: T, fn: Callable[[T], T]) -> None:
        super().__init__()
        self._fn = fn
        self._value = initial
        self._unsubs: list[Teardown] = [trigger.subscribe(lambda _: self.refresh()) for trigger in triggers]

    async def refresh(self) -> None:
        """Recompute now; emit if the value changed."""
        new = self._fn(self._value)
        if new != self._value:
            self._value = new
            await self._notify(new)

    @property
    def value(self) -> T:
        return self._value

    def close(self) -> None:
        """Detach from all triggers. Idempotent."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._value!r}, subs={len(self._subs)})"


class Computed[T](_Computed[T]):
    """Compute immediately and refresh inline when an explicit trigger emits. With no triggers, call
    :meth:`refresh` to recompute. Subscribers receive only changes to the result.

    Supplying ``initial`` passes it to the first computation and passes the previous result to each
    subsequent computation. Return a new value when changing retained state."""

    @overload
    def __init__(self, *triggers: Subscribable[Any] | Readable[Any], fn: Callable[[], T]) -> None: ...

    @overload
    def __init__(self, *triggers: Subscribable[Any] | Readable[Any], initial: T, fn: Callable[[T], T]) -> None: ...

    def __init__(
        self,
        *triggers: Subscribable[Any] | Readable[Any],
        fn: Callable[[], T] | Callable[[T], T],
        initial: T | _UnsetType = _UNSET,
    ) -> None:
        if initial is _UNSET:
            compute = cast("Callable[[], T]", fn)
            super().__init__(*triggers, initial=compute(), fn=lambda _: compute())
        else:
            step = cast("Callable[[T], T]", fn)
            super().__init__(*triggers, initial=step(cast("T", initial)), fn=step)


class AsyncComputed[T](Subscribable[T]):
    """Like :class:`Computed`, for an async ``fn``: work out the value again in the background each time a trigger
    emits, or now with :meth:`refresh`. A new run cancels the run in progress, whose answer would be for old inputs.
    The first run starts at the first trigger or :meth:`refresh`, and the value is ``initial`` until it ends.
    Subscribers receive only changes to the result. A run that raises keeps the last value: the error is logged, and
    :meth:`refresh` raises it too. :attr:`running` says whether a run is in progress."""

    def __init__(
        self, *triggers: Subscribable[Any] | Readable[Any], initial: T, fn: Callable[[], Awaitable[T]]
    ) -> None:
        super().__init__()
        self._fn = fn
        self._value = initial
        self._run: asyncio.Task[None] | None = None
        self._running = Cell(False)
        self._running_view = ReadableView(self._running)
        self._unsubs: list[Teardown] = [trigger.subscribe(self._on_trigger) for trigger in triggers]

    async def refresh(self) -> None:
        """Work out the value again now, and return once it is set. When a trigger starts a newer run meanwhile, wait
        for that one instead."""
        run = await self._restart()
        while True:
            try:
                await asyncio.shield(run)
                return
            except asyncio.CancelledError:
                caller = asyncio.current_task()
                if not run.cancelled() or (caller is not None and caller.cancelling()):
                    raise
                if self._run is None:  # close() cancelled the run
                    return
                run = self._run

    @property
    def value(self) -> T:
        return self._value

    @property
    def running(self) -> Readable[bool]:
        """Whether a run is in progress: true from its start until the last run ends."""
        return self._running_view

    def close(self) -> None:
        """Detach from all triggers and cancel the run in progress. Idempotent. :meth:`refresh` still works."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []
        if self._run is not None:
            self._run.cancel()
            self._run = None
            spawn(self._running.set(False), name=f"{type(self).__name__} close", log=log)

    async def _on_trigger(self, _value: object) -> None:
        await self._restart()

    async def _restart(self) -> asyncio.Task[None]:
        if self._run is not None:
            self._run.cancel()
        run = self._run = spawn(self._work_out(), name=f"{type(self).__name__} run", log=log)
        await self._running.set(True)
        if self._run is None:  # every run ended while the subscribers heard of this one's start
            await self._running.set(False)
        return run

    async def _work_out(self) -> None:
        try:
            new = await self._fn()
        except Exception:
            if self._run is asyncio.current_task():
                self._run = None
                await self._running.set(False)
            raise
        if self._run is not asyncio.current_task():  # an fn that swallowed its cancel: the answer is for old inputs
            return
        self._run = None  # from here on, a trigger starts a new run and leaves this delivery alone
        await self._running.set(False)
        if new != self._value:
            self._value = new
            await self._notify(new)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._value!r}, running={self._run is not None}, subs={len(self._subs)})"


class Derived[S, T](Subscribable[T]):
    """Map the current source value immediately and recompute on each emission. Subscribers receive
    only changes to the mapped value."""

    def __init__(self, source: Readable[S], *, fn: Callable[[S], T]) -> None:
        super().__init__()
        self._fn = fn
        self._value: T = fn(source.value)
        self._unsub = source.subscribe(self._update)

    async def _update(self, value: S) -> None:
        new = self._fn(value)
        if new != self._value:
            self._value = new
            await self._notify(new)

    @property
    def value(self) -> T:
        return self._value

    def close(self) -> None:
        """Detach from the source. Idempotent."""
        self._unsub()

    def __repr__(self) -> str:
        return f"Derived({self._value!r}, subs={len(self._subs)})"
