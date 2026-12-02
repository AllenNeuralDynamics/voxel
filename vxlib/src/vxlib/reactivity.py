"""Reactive state and events for synchronous and asynchronous subscribers."""

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast, final, overload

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


class ReactiveQuery[T](Subscribable[T]):
    """Serialize calls to the async query. Each :meth:`get` reads afresh and publishes the first result
    and subsequent changes. Triggers coalesce background reads. A trigger during a read schedules another pass."""

    def __init__(self, *triggers: Subscribable[Any], fn: Callable[[], Awaitable[T]]) -> None:
        super().__init__()
        self._fn = fn
        self._value: T | _UnsetType = _UNSET
        self._lock = asyncio.Lock()
        self._dirty = False
        self._closed = False
        self._task: asyncio.Task[None] | None = None
        self._unsubs: list[Teardown] = []
        self.add_triggers(*triggers)

    @property
    def cache(self) -> T | None:
        """Last completed value (may be stale); ``None`` until the first compute."""
        return None if isinstance(self._value, _UnsetType) else self._value

    async def get(self) -> T:
        """Recompute now; emit if the completed value changed; return the fresh value."""
        async with self._lock:
            new = await self._fn()
            current = self._value
            if current is _UNSET or new != current:
                self._value = new
                await self._notify(new)
            return new

    def add_trigger(self, trigger: Subscribable[Any]) -> Teardown:
        """Subscribe to one trigger and return a teardown for that trigger."""
        if self._closed:
            raise RuntimeError(f"{type(self).__name__} is closed")
        unsub = trigger.subscribe(self._on_trigger)
        active = True

        def teardown() -> None:
            nonlocal active
            if not active:
                return
            active = False
            unsub()
            with contextlib.suppress(ValueError):
                self._unsubs.remove(teardown)

        self._unsubs.append(teardown)
        return teardown

    def add_triggers(self, *triggers: Subscribable[Any]) -> list[Teardown]:
        return [self.add_trigger(trigger) for trigger in triggers]

    def clear_triggers(self) -> None:
        """Detach all triggers and cancel any pending background refresh. Idempotent."""
        for unsub in list(self._unsubs):
            unsub()
        self._unsubs = []
        self._dirty = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    def close(self) -> None:
        """Detach triggers, cancel the background refresh, and reject new triggers. Explicit reads remain available."""
        self._closed = True
        self.clear_triggers()

    def _on_trigger(self, _value: Any) -> None:
        if self._closed:
            return
        self._dirty = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        try:
            while self._dirty and not self._closed:
                self._dirty = False
                await self.get()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Error refreshing %s", type(self).__name__)

    def __repr__(self) -> str:
        return f"ReactiveQuery(cached={self._value is not _UNSET}, subs={len(self._subs)})"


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
