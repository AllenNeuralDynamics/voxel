"""Reactive values: an async computed value that works itself out again when its triggers change."""

import asyncio
import logging

import pytest
from vxlib.reactivity import AsyncComputed, Cell


async def test_a_trigger_works_out_the_value_again_in_the_background() -> None:
    source = Cell(1.0)

    async def doubled() -> float:
        return source.value * 2

    computed = AsyncComputed(source, initial=0.0, fn=doubled)
    seen: list[float] = []
    changed = asyncio.Event()

    def record(new: float) -> None:
        seen.append(new)
        changed.set()

    computed.subscribe(record)
    assert computed.value == 0.0

    await source.set(7.0)
    await asyncio.wait_for(changed.wait(), 2)

    assert computed.value == 14.0
    assert seen == [14.0]


async def test_a_new_run_cancels_the_run_in_progress_so_an_old_answer_is_never_set() -> None:
    source = Cell("first")
    started, release_first = asyncio.Event(), asyncio.Event()
    cancelled: list[str] = []

    async def slow_echo() -> str:
        wanted = source.value
        if wanted == "first":
            started.set()
            try:
                await release_first.wait()
            except asyncio.CancelledError:
                cancelled.append(wanted)
                raise
        return wanted

    computed = AsyncComputed(source, initial="", fn=slow_echo)
    first = asyncio.create_task(computed.refresh())
    await asyncio.wait_for(started.wait(), 2)

    await source.set("second")
    await asyncio.wait_for(first, 2)  # refresh waits for the newer run that the trigger started

    assert cancelled == ["first"]
    assert computed.value == "second"


async def test_running_is_true_from_the_start_of_a_run_until_it_ends() -> None:
    release = asyncio.Event()
    seen: list[bool] = []

    async def wait_for_release() -> int:
        await release.wait()
        return 1

    computed = AsyncComputed(initial=0, fn=wait_for_release)
    computed.running.subscribe(seen.append)
    refreshing = asyncio.create_task(computed.refresh())
    await asyncio.sleep(0)
    assert computed.running.value

    release.set()
    await asyncio.wait_for(refreshing, 2)

    assert not computed.running.value
    assert seen == [True, False]


async def test_a_failed_run_keeps_the_last_value_and_refresh_raises_it(caplog: pytest.LogCaptureFixture) -> None:
    fail = False

    async def answer() -> int:
        if fail:
            raise OSError("store unreachable")
        return 1

    computed = AsyncComputed(initial=0, fn=answer)
    await computed.refresh()
    fail = True

    with caplog.at_level(logging.ERROR), pytest.raises(OSError, match="store unreachable"):
        await computed.refresh()

    assert computed.value == 1
    assert not computed.running.value
    assert "failed" in caplog.text


async def test_close_detaches_the_triggers_and_cancels_the_run_in_progress() -> None:
    source = Cell(1)
    started, never = asyncio.Event(), asyncio.Event()
    runs: list[int] = []

    async def hang() -> int:
        runs.append(source.value)
        started.set()
        await never.wait()
        return source.value

    computed = AsyncComputed(source, initial=0, fn=hang)
    waiting = asyncio.create_task(computed.refresh())
    await asyncio.wait_for(started.wait(), 2)

    computed.close()
    await asyncio.wait_for(waiting, 2)  # refresh returns: the run was cancelled by close, not by a newer run
    await source.set(2)
    await asyncio.sleep(0)

    assert runs == [1]
    assert computed.value == 0
