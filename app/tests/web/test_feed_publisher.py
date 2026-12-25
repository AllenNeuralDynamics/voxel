"""Tests for the feed's publisher: what each connection gets, and when, and how many readers it takes."""

import asyncio

import pytest
from vxl_app.api.feed import CAP_REACHED, FRAME_READERS, STATE_READERS, FeedPublisher
from vxl_app.api.transport import ConnectionClosedError, MemoryTransport
from vxlib.imaging import StagePosition


async def test_a_new_connection_starts_with_every_topic_under_the_prefix() -> None:
    publisher = FeedPublisher("stations.s1")
    publisher.publish({"status": "idle", "error": "no rig"})
    publisher.publish({"error": None})

    async with publisher.state.connect() as connection:
        first = await anext(connection)

    assert first.full
    assert first.topics == {"stations.s1.status": "idle"}
    assert first == publisher.state.snapshot()


async def test_a_slow_reader_gets_1_message_with_the_newest_value_of_each_topic() -> None:
    publisher = FeedPublisher("lab")

    async with publisher.state.connect() as connection:
        first = await anext(connection)
        for value in range(5):
            publisher.publish({"a": value})
        publisher.publish({"b": 1})
        waiting = await anext(connection)

    assert not waiting.full
    assert waiting.topics == {"lab.a": 4, "lab.b": 1}
    assert first.merge(waiting) == publisher.state.snapshot()


async def test_replace_starts_every_reader_over_and_drops_every_frame_kept() -> None:
    publisher = FeedPublisher("lab")
    publisher.publish({"a": 1, "b": 2})

    async with publisher.state.connect() as state, publisher.frames.connect() as frames:
        await anext(state)
        publisher.publish({"b": 3})
        publisher.publish_frame("frames.camera.overview", b"old", None)
        publisher.replace({"a": 3, "gone": None})
        publisher.close()
        left = [message async for message in frames]
        (last,) = [message async for message in state]

    assert [(frame.full, frame.topics) for frame in left] == [(True, {})]
    assert last.full
    assert last.topics == {"lab.a": 3}


async def test_a_new_frame_connection_starts_with_the_newest_frame_of_each_topic_linked_to_the_state() -> None:
    publisher = FeedPublisher("lab")
    position = StagePosition(x=1, y=2, z=3)
    publisher.publish_frame("frames.camera.overview", b"before", None)
    publisher.publish_frame("frames.camera.viewport", b"zoom", None)
    publisher.publish({"a": 1})
    publisher.publish_frame("frames.camera.overview", b"newest", position)

    async with publisher.frames.connect() as frames:
        first = await anext(frames)

    assert first.full
    assert {topic: value and value.frame for topic, value in first.topics.items()} == {
        "lab.frames.camera.overview": b"newest",
        "lab.frames.camera.viewport": b"zoom",
    }
    newest = first.topics["lab.frames.camera.overview"]
    assert newest is not None
    assert (newest.position_um, newest.state) == (position, publisher.state.snapshot().cursor)


async def test_a_removed_frame_topic_goes_from_open_connections_and_from_new_ones() -> None:
    publisher = FeedPublisher("lab")
    publisher.publish_frame("frames.camera.overview", b"frame", None)
    publisher.publish_frame("frames.other.overview", b"other", None)

    async with publisher.frames.connect() as frames:
        await anext(frames)
        publisher.remove_frames(["frames.camera.overview", "frames.camera.viewport"])
        removed = await anext(frames)
    async with publisher.frames.connect() as frames:
        first = await anext(frames)

    assert removed.topics == {"lab.frames.camera.overview": None}
    assert first.topics.keys() == {"lab.frames.other.overview"}


async def test_close_ends_each_connection_after_its_last_message_and_refuses_new_ones() -> None:
    publisher = FeedPublisher("lab")

    async with publisher.state.connect() as connection:
        publisher.publish({"a": 1})
        publisher.close()
        seen = [message async for message in connection]

    assert [message.topics for message in seen] == [{"lab.a": 1}]
    with pytest.raises(RuntimeError, match="closed"):
        async with publisher.state.connect():
            pass


async def test_a_number_that_is_not_finite_is_published_as_null_and_an_empty_frame_is_refused() -> None:
    publisher = FeedPublisher("lab")

    publisher.publish({"power": float("nan"), "limit": float("inf"), "nested": {"ok": 1.5}})

    assert publisher.state.snapshot().topics == {"lab.nested": {"ok": 1.5}}
    with pytest.raises(ValueError, match="at least 1 byte"):
        publisher.publish_frame("frames.camera.overview", b"", None)


@pytest.mark.parametrize(("feed", "cap"), [("state", STATE_READERS), ("frames", FRAME_READERS)])
async def test_a_reader_over_the_cap_is_closed_with_a_reason_and_the_last_place_stays_the_labs(
    feed: str, cap: int
) -> None:
    publisher, transport = FeedPublisher("stations.s"), MemoryTransport()
    publisher.routes(transport, "/s")

    async with asyncio.timeout(5):
        readers = [await transport.connect(f"memory:/s/feed/{feed}") for _ in range(cap - 1)]
        for reader in readers:
            await reader.receive()  # each reader counts once it has its first message
        over = await transport.connect(f"memory:/s/feed/{feed}")
        with pytest.raises(ConnectionClosedError) as refused:
            await over.receive()
        await readers[0].close()
        await asyncio.sleep(0.01)  # the publisher sees the reader leave
        again = await (await transport.connect(f"memory:/s/feed/{feed}")).receive()

    assert (refused.value.code, refused.value.reason) == (
        CAP_REACHED,
        "Cap reached. Use a window that is already open.",
    )
    assert again
