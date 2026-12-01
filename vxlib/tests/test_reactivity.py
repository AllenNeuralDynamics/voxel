"""Reactive values: a query that recomputes when its triggers change."""

import asyncio

from vxlib.reactivity import Cell, ReactiveQuery


async def test_a_change_of_a_trigger_recomputes_a_reactive_query() -> None:
    source = Cell(1.0)

    async def doubled() -> float:
        return source.value * 2

    query = ReactiveQuery(source, fn=doubled)
    recomputed = asyncio.Event()
    query.subscribe(lambda new: recomputed.set() if new == 14.0 else None)

    await source.set(7.0)

    await asyncio.wait_for(recomputed.wait(), 2)
    assert query.cache == 14.0
