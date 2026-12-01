"""Tests for the feed over real sockets: a publisher behind its 2 WebSockets, read by the client."""

import asyncio
from contextlib import aclosing

import pytest
from starlette.applications import Starlette

from vxl.web.client import FeedClient
from vxl.web.feed import FeedPublisher
from vxl.web.sockets import FeedSockets, Listener


def _app(publisher: FeedPublisher) -> Starlette:
    return Starlette(routes=FeedSockets(publisher).routes("/api/stations/s"))


@pytest.mark.slow
async def test_a_reader_connects_again_and_starts_over_from_a_full_message() -> None:
    first_publisher, second_publisher = FeedPublisher("stations.s"), FeedPublisher("stations.s")
    first_publisher.publish({"status": "idle"})
    second_publisher.publish({"status": "active"})

    async with asyncio.timeout(10):
        async with Listener(_app(first_publisher)) as listener:
            port = listener.port
            client = FeedClient(f"ws://127.0.0.1:{port}/api/stations/s")
            messages = client.state()
            before = await anext(messages)
        async with Listener(_app(second_publisher), port=port), aclosing(messages):
            after = await anext(messages)

    assert (before.full, before.topics) == (True, {"stations.s.status": "idle"})
    assert (after.full, after.topics) == (True, {"stations.s.status": "active"})
    assert after.cursor.stream_id != before.cursor.stream_id
