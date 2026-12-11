"""The feed: the messages that a service publishes, its server passes on and a window reads, and the sending end that
gives them to each reader in order.

A feed topic is a dotted name under its publisher's prefix, such as ``stations.<id>.instrument.devices.camera``. It
is not a rigup device topic, such as ``live`` or ``props.update``.
"""

import asyncio
import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Generator, Iterable, Mapping
from contextlib import AbstractContextManager, contextmanager
from struct import Struct
from typing import Protocol, Self, cast

import msgpack
from pydantic import Field, JsonValue, model_validator
from starlette.routing import BaseRoute
from vxlib.schema import FrozenModel
from vxlib.vector import StagePosition

from vxl.web.transport import Connection, ConnectionClosedError, Transport

logger = logging.getLogger(__name__)

STATE_READERS = 10
"""The most state readers of 1 relay. The last place is kept for a lab's uplink, so other readers get 1 fewer."""

FRAME_READERS = 4
"""The most frame readers of 1 relay, the lab's uplink included as for :data:`STATE_READERS`. Frames cost the most."""

CAP_REACHED = 1013
"""The close code for a reader over the cap ("Try Again Later")."""

FEED_CLOSED = 1012
"""The close code when the relay has no source ("Service Restart"): the reader dials again after a wait."""

_MAGIC = b"VXFP"
_FRAMING_VERSION = 1
_PREFIX = Struct(">4sBI")
"""The start of a packed frame message: the magic, the framing version, and the length of the header."""

_MAX_HEADER_BYTES = 64 * 1024


class FeedCursor(FrozenModel):
    """A place in 1 ordered stream of messages. Within a ``stream_id``, ``seq`` only goes up."""

    stream_id: str = Field(min_length=1)
    seq: int = Field(ge=0)

    def check_follows(self, earlier: Self) -> None:
        """Raise :class:`ValueError` unless this cursor comes after ``earlier`` in the same stream."""
        if self.stream_id != earlier.stream_id:
            raise ValueError(f"stream {self.stream_id} does not continue stream {earlier.stream_id}")
        if self.seq <= earlier.seq:
            raise ValueError(f"message {self.seq} does not come after message {earlier.seq}")


class StateMessage(FrozenModel):
    """A message on the state socket. ``topics`` holds each topic that changed with its new value; ``None`` removes
    the topic. A ``full`` message holds every topic, and its reader starts over from it."""

    cursor: FeedCursor
    sent_at_unix_us: int = Field(ge=0)
    full: bool = False
    topics: dict[str, JsonValue]

    @model_validator(mode="after")
    def _a_full_message_removes_nothing(self) -> Self:
        if self.full and any(value is None for value in self.topics.values()):
            raise ValueError("a full message cannot remove a topic")
        return self

    def merge(self, later: Self) -> Self:
        """This message with ``later`` applied: the newest value of each topic, at the cursor of ``later``. A full
        ``later`` replaces this message. Raise :class:`ValueError` when a ``later`` that is not full does not come
        after this message in the same stream."""
        if later.full:
            return later
        later.cursor.check_follows(self.cursor)
        topics = {**self.topics, **later.topics}
        if self.full:
            topics = {topic: value for topic, value in topics.items() if value is not None}
        return self.model_copy(
            update={"cursor": later.cursor, "sent_at_unix_us": later.sent_at_unix_us, "topics": topics}
        )


class FeedFrame(FrozenModel):
    """The value of a frame topic: 1 camera frame as packed VXSF bytes, unopened, the state cursor it belongs to, and
    the stage position for it. ``position_um`` is ``None`` when the stage position is unknown."""

    state: FeedCursor
    position_um: StagePosition | None = None
    frame: bytes = Field(min_length=1)


class FrameMessage(FrozenModel):
    """A message on the frame socket: the newest frame of each topic in it; ``None`` removes the topic. It usually
    holds 1 topic, and more when frames waited for a slow reader. A ``full`` message holds every frame kept, and its
    reader starts over from it."""

    cursor: FeedCursor
    sent_at_unix_us: int = Field(ge=0)
    full: bool = False
    topics: dict[str, FeedFrame | None]

    @model_validator(mode="after")
    def _a_full_message_removes_nothing(self) -> Self:
        if self.full and any(value is None for value in self.topics.values()):
            raise ValueError("a full message cannot remove a topic")
        return self

    def merge(self, later: Self) -> Self:
        """This message with ``later`` applied: the newest frame of each topic, at the cursor of ``later``. A full
        ``later`` replaces this message. Raise :class:`ValueError` when a ``later`` that is not full does not come
        after this message in the same stream."""
        if later.full:
            return later
        later.cursor.check_follows(self.cursor)
        topics = {**self.topics, **later.topics}
        if self.full:
            topics = {topic: value for topic, value in topics.items() if value is not None}
        return self.model_copy(
            update={"cursor": later.cursor, "sent_at_unix_us": later.sent_at_unix_us, "topics": topics}
        )

    def pack(self) -> bytes:
        """Serialize as a VXFP packet: the prefix, a MessagePack header, then each topic's frame in the
        order of the header's topics. A removed topic is ``None`` in the header and has no bytes."""
        header = {
            "cursor": self.cursor.model_dump(),
            "sent_at_unix_us": self.sent_at_unix_us,
            "full": self.full,
            "topics": {
                topic: value
                and {
                    "state": value.state.model_dump(),
                    "position_um": value.position_um and value.position_um.model_dump(),
                    "frame_byte_length": len(value.frame),
                }
                for topic, value in self.topics.items()
            },
        }
        packed = cast("bytes", msgpack.packb(header, use_bin_type=True))
        if len(packed) > _MAX_HEADER_BYTES:
            raise ValueError(f"VXFP header is too large: {len(packed)} bytes")
        frames = b"".join(value.frame for value in self.topics.values() if value is not None)
        return _PREFIX.pack(_MAGIC, _FRAMING_VERSION, len(packed)) + packed + frames

    @classmethod
    def from_packed(cls, packed: bytes | bytearray | memoryview) -> Self:
        """Parse a VXFP packet, leaving each VXSF frame unopened. Raise :class:`ValueError` when the bytes
        are not 1 whole packet of that version."""
        packet = memoryview(packed)
        if len(packet) < _PREFIX.size:
            raise ValueError("VXFP packet is truncated before its prefix")
        magic, version, header_length = _PREFIX.unpack_from(packet)
        if magic != _MAGIC:
            raise ValueError("invalid VXFP magic")
        if version != _FRAMING_VERSION:
            raise ValueError(f"unsupported VXFP framing version: {version}")
        if not 0 < header_length <= _MAX_HEADER_BYTES:
            raise ValueError(f"invalid VXFP header length: {header_length}")

        offset = _PREFIX.size + header_length
        try:
            header = msgpack.unpackb(packet[_PREFIX.size : offset], raw=False)
            topics: dict[str, FeedFrame | None] = {}
            for topic, entry in header["topics"].items():
                if entry is None:
                    topics[topic] = None
                    continue
                frame = bytes(packet[offset : offset + entry["frame_byte_length"]])
                if len(frame) != entry["frame_byte_length"]:
                    raise ValueError(f"VXFP packet is truncated in the frame of {topic}")
                topics[topic] = FeedFrame(state=entry["state"], position_um=entry["position_um"], frame=frame)
                offset += len(frame)
            message = cls(
                cursor=header["cursor"], sent_at_unix_us=header["sent_at_unix_us"], full=header["full"], topics=topics
            )
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError("invalid VXFP header") from error
        if offset != len(packet):
            raise ValueError(f"VXFP packet has {len(packet) - offset} bytes after its last frame")
        return message


class _Message(Protocol):
    """What the 2 kinds of message share for a reader: a place in their stream, and the merge rule."""

    @property
    def cursor(self) -> FeedCursor: ...

    def merge(self, later: Self) -> Self: ...


class _Waiting[M: _Message]:
    """What waits for 1 reader: at most 1 message, merged from every message since the reader last took one."""

    def __init__(self, message: M | None = None) -> None:
        self._message = message
        self._ended = False
        self._ready = asyncio.Event()

    def offer(self, message: M) -> None:
        if self._message is None or self._message.cursor.stream_id != message.cursor.stream_id:
            self._message = message  # what waits from an older stream is of no use to the reader
        else:
            self._message = self._message.merge(message)
        self._ready.set()

    def end(self) -> None:
        self._ended = True
        self._ready.set()

    async def take(self) -> M:
        while self._message is None:
            if self._ended:
                raise StopAsyncIteration
            self._ready.clear()
            await self._ready.wait()
        message, self._message = self._message, None
        return message


class FeedConnection[M: _Message]:
    """An asynchronous reader with one pending message. While the reader is busy, newer values for each
    topic supersede earlier ones. Closing the source lets the reader drain that message before iteration ends."""

    def __init__(self, waiting: _Waiting[M]) -> None:
        self._waiting = waiting

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> M:
        return await self._waiting.take()


class FeedRelay:
    """Keep the current state topics and latest frame per topic for new readers. A full state message
    opens the relay to connections. Until then, incremental state messages are ignored. Frame messages
    update a separate snapshot and cannot open the relay."""

    def __init__(self) -> None:
        self._state = StateMessage(
            cursor=FeedCursor(stream_id=uuid.uuid4().hex, seq=0), sent_at_unix_us=self._now_us(), full=True, topics={}
        )
        self._frames = FrameMessage(
            cursor=FeedCursor(stream_id=uuid.uuid4().hex, seq=0), sent_at_unix_us=self._now_us(), full=True, topics={}
        )
        self._state_readers: set[_Waiting[StateMessage]] = set()
        self._frame_readers: set[_Waiting[FrameMessage]] = set()
        self._closed = True  # until the first full message
        self._text: tuple[StateMessage, str] | None = None
        self._packet: tuple[FrameMessage, bytes] | None = None

    @property
    def closed(self) -> bool:
        """Connections are refused until a full state message opens the relay."""
        return self._closed

    def snapshot(self) -> StateMessage:
        """Every state topic as of now, as 1 full message."""
        return self._state

    def send(self, message: StateMessage) -> None:
        """Give a state message to every state connection. A full message replaces every topic kept and opens a
        closed relay. While the relay is closed, a message that is not full is dropped."""
        if self._closed and not message.full:
            return
        self._state = self._state.merge(message)
        self._closed = False
        for reader in self._state_readers:
            reader.offer(message)

    def send_frames(self, message: FrameMessage) -> None:
        """Give a frame message to every frame connection. A full message replaces every frame kept. Raise
        :class:`ValueError`, and give it to none, when a message that is not full does not come after the last one of
        its stream."""
        self._frames = self._frames.merge(message)
        for reader in self._frame_readers:
            reader.offer(message)

    @contextmanager
    def connect(self) -> Generator[FeedConnection[StateMessage]]:
        """A connection to the state topics. Its first message is full."""
        with self._reader(self._state_readers, _Waiting(self._state)) as connection:
            yield connection

    @contextmanager
    def connect_frames(self) -> Generator[FeedConnection[FrameMessage]]:
        """A connection to the frame topics. Its first message is full."""
        with self._reader(self._frame_readers, _Waiting(self._frames)) as connection:
            yield connection

    async def write_to(self, connection: Connection) -> None:
        """Send the state feed on ``connection`` until either side ends it, each message as JSON text. The first
        message is full. A closed relay, or 1 over :data:`STATE_READERS`, closes the connection with a reason."""
        await self._write(connection, self._state_readers, STATE_READERS, self.connect, self._as_text)

    async def write_frames_to(self, connection: Connection) -> None:
        """Send the frames feed on ``connection`` as :meth:`write_to` does, each message as a VXFP packet, with the
        cap :data:`FRAME_READERS`."""
        await self._write(connection, self._frame_readers, FRAME_READERS, self.connect_frames, self._as_packet)

    async def read_from(self, connection: Connection) -> None:
        """Give each state message that arrives on ``connection`` to this relay, until it closes. A message that
        cannot be read, or does not follow the last one, is dropped."""
        async for data in connection:
            with _dropping():
                self.send(StateMessage.model_validate_json(data))

    async def read_frames_from(self, connection: Connection) -> None:
        """Give each frame message that arrives on ``connection`` to this relay, as :meth:`read_from` does."""
        async for data in connection:
            with _dropping():
                self.send_frames(FrameMessage.from_packed(data if isinstance(data, bytes) else data.encode()))

    def close(self) -> None:
        """The source is gone: end every connection after the message that waits for it, drop every frame kept, and
        accept none until the next full state message."""
        self._closed = True
        self._frames = self._frames.model_copy(update={"topics": {}})
        for reader in (*self._state_readers, *self._frame_readers):
            reader.end()

    @contextmanager
    def _reader[M: _Message](self, readers: set[_Waiting[M]], waiting: _Waiting[M]) -> Generator[FeedConnection[M]]:
        if self._closed:
            raise RuntimeError("the feed is closed")
        readers.add(waiting)
        try:
            yield FeedConnection(waiting)
        finally:
            readers.discard(waiting)
            waiting.end()

    async def _write[M: _Message](
        self,
        connection: Connection,
        readers: set[_Waiting[M]],
        cap: int,
        connect: Callable[[], AbstractContextManager[FeedConnection[M]]],
        encode: Callable[[M], str | bytes],
    ) -> None:
        if self._closed:
            await connection.close("the feed is closed", code=FEED_CLOSED)
            return
        if len(readers) >= cap - 1:  # the last place is the lab's
            await connection.close("Cap reached. Use a window that is already open.", code=CAP_REACHED)
            return
        with connect() as reader:

            async def forward() -> None:
                async for message in reader:
                    await connection.send(encode(message))

            async def until_gone() -> None:
                async for _ in connection:  # a reader sends nothing: this waits for its close
                    pass

            await _first(forward(), until_gone())
        if self._closed:
            await connection.close("the feed is closed", code=FEED_CLOSED)

    def _as_text(self, message: StateMessage) -> str:
        """The JSON of ``message``, made once for every reader."""
        if self._text is None or self._text[0] is not message:
            self._text = (message, message.model_dump_json(warnings=False))
        return self._text[1]

    def _as_packet(self, message: FrameMessage) -> bytes:
        """The VXFP packet of ``message``, made once for every reader."""
        if self._packet is None or self._packet[0] is not message:
            self._packet = (message, message.pack())
        return self._packet[1]

    @staticmethod
    def _now_us() -> int:
        return time.time_ns() // 1_000


@contextmanager
def _dropping() -> Generator[None]:
    """Drop a message that cannot be read or does not follow the last one, and say so in the log."""
    try:
        yield
    except ValueError as error:  # a validation error is one too
        logger.warning("Dropped a feed message: %s", error)


async def _first(*running: Coroutine[object, object, None]) -> None:
    """Run each coroutine until the first one ends, then cancel the others. A closed connection ends one."""
    tasks = [asyncio.ensure_future(each) for each in running]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, Exception) and not isinstance(result, ConnectionClosedError):
                raise result


def feed_routes(relay: FeedRelay, transport: Transport, prefix: str = "") -> list[BaseRoute]:
    """The routes that give ``relay`` to readers: its state feed at ``<prefix>/feed/state`` and its frames feed at
    ``<prefix>/feed/frames``."""
    return [
        *transport.serve(f"{prefix}/feed/state", relay.write_to),
        *transport.serve(f"{prefix}/feed/frames", relay.write_frames_to),
    ]


async def keep_reading(
    transport: Transport,
    address: str,
    read: Callable[[Connection], Awaitable[None]],
    *,
    lost: Callable[[str], None] | None = None,
    first_wait_s: float = 0.5,
    max_wait_s: float = 5.0,
) -> None:
    """Dial ``address`` and ``read`` the connection, again and again, until cancelled. ``lost`` gets the reason each
    time a connection ends or cannot open. The wait before the next dial doubles from ``first_wait_s`` to
    ``max_wait_s``, and starts over after a connection that stayed open that long."""
    wait = first_wait_s
    loop = asyncio.get_running_loop()
    while True:
        reason, opened = "the feed closed", loop.time()
        try:
            connection = await transport.connect(address)
            try:
                await read(connection)
            finally:
                await connection.close()
        except ConnectionClosedError as closed:
            reason = closed.reason or reason
        except Exception as error:  # such as a source that is gone, or that answers with something else
            reason = repr(error)
        if lost is not None:
            lost(reason)
        if loop.time() - opened >= max_wait_s:
            wait = first_wait_s
        await asyncio.sleep(wait)
        wait = min(wait * 2, max_wait_s)


class FeedPublisher(FeedRelay):
    """Makes the messages of 1 service from its topics and gives them to every connection. Every topic gets ``prefix``
    in front, such as ``stations.<id>``."""

    def __init__(self, prefix: str) -> None:
        super().__init__()
        self._prefix = prefix
        self.replace({})  # a publisher is its own source: it is open from the start

    def publish(self, topics: Mapping[str, JsonValue]) -> None:
        """Send the topics that changed, each with its new value. ``None`` removes a topic, and so does a number that
        JSON cannot hold (NaN or an infinity)."""
        if topics:
            self._publish(full=False, topics={self._name(topic): self._held(value) for topic, value in topics.items()})

    def replace(self, topics: Mapping[str, JsonValue]) -> None:
        """Send every topic as 1 full message, from which each reader starts over, and drop every frame kept."""
        held = {self._name(topic): self._held(value) for topic, value in topics.items()}
        self._publish(full=True, topics={topic: value for topic, value in held.items() if value is not None})
        self._send_frames(full=True, topics={})

    def publish_frame(self, topic: str, frame: bytes, position_um: StagePosition | None) -> None:
        """Send 1 camera frame, as packed VXSF bytes, linked to the state as of now. Raise :class:`ValueError` for a
        frame with no bytes."""
        if not frame:
            raise ValueError("a frame holds at least 1 byte")
        value = FeedFrame(state=self._state.cursor, position_um=position_um, frame=frame)
        self._send_frames(full=False, topics={self._name(topic): value})

    def remove_frames(self, topics: Iterable[str]) -> None:
        """Remove frame topics, so no reader shows their frames any longer. A topic with no frame kept is skipped."""
        removed: dict[str, FeedFrame | None] = {
            name: None for name in map(self._name, topics) if name in self._frames.topics
        }
        if removed:
            self._send_frames(full=False, topics=removed)

    def _name(self, topic: str) -> str:
        return f"{self._prefix}.{topic}"

    @staticmethod
    def _held(value: JsonValue) -> JsonValue:
        """``value``, or ``None`` for a number that JSON cannot hold: it would be written as ``null``, which removes
        the topic at a reader, and which a reader refuses in a full message."""
        return None if isinstance(value, float) and not math.isfinite(value) else value

    def _send_frames(self, *, full: bool, topics: dict[str, FeedFrame | None]) -> None:
        cursor = self._frames.cursor.model_copy(update={"seq": self._frames.cursor.seq + 1})
        self.send_frames(FrameMessage(cursor=cursor, sent_at_unix_us=self._now_us(), full=full, topics=topics))

    def _publish(self, *, full: bool, topics: dict[str, JsonValue]) -> None:
        # Built without validation: the values are JSON already, and checking a large one again costs milliseconds.
        self.send(
            StateMessage.model_construct(
                cursor=self._state.cursor.model_copy(update={"seq": self._state.cursor.seq + 1}),
                sent_at_unix_us=self._now_us(),
                full=full,
                topics=topics,
            )
        )


__all__ = [
    "CAP_REACHED",
    "FEED_CLOSED",
    "FRAME_READERS",
    "STATE_READERS",
    "FeedConnection",
    "FeedCursor",
    "FeedFrame",
    "FeedPublisher",
    "FeedRelay",
    "FrameMessage",
    "StateMessage",
    "feed_routes",
    "keep_reading",
]
