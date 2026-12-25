"""The feed: the messages that a service publishes (:class:`FeedPublisher`), its server passes on
(:class:`FeedRelay`) and a window reads, over a :class:`~vxl_app.api.transport.Connection`.

A feed has 2 streams (:class:`FeedStream`): its state, whose messages (:class:`StateMessage`) go as JSON text, and its
camera frames, whose messages (:class:`FrameMessage`) go as VXFP packets. A message holds the topics that changed, at a
place in its stream (:class:`~vxlib.schema.StreamCursor`).

A feed topic is a dotted name under its publisher's prefix, such as ``stations.<id>.session.info``: the path of its
value in the data that it comes from. It is not a rigup device topic, such as ``live`` or ``props.update``."""

import asyncio
import logging
import math
import time
import uuid
from abc import abstractmethod
from collections.abc import AsyncGenerator, Iterable, Mapping
from contextlib import asynccontextmanager
from struct import Struct
from typing import Any, Final, Self, cast

import msgpack
from pydantic import Field, JsonValue, model_validator
from starlette.routing import BaseRoute
from vxlib.imaging import StagePosition
from vxlib.reactivity import Cell, Readable
from vxlib.schema import FrozenModel, StreamCursor, TopicModel

from vxl_app.api.transport import Connection, ConnectionClosedError, Transport

logger = logging.getLogger(__name__)


STATE_READERS = 10
"""The most state readers of 1 relay. The last place is kept for a hub's uplink, so other readers get 1 fewer."""

FRAME_READERS = 4
"""The most frame readers of 1 relay, the hub's uplink included as for :data:`STATE_READERS`. Frames cost the most."""

CAP_REACHED = 1013
"""The close code for a reader over the cap ("Try Again Later")."""

FEED_CLOSED = 1012
"""The close code when the stream has no source ("Service Restart"): the reader dials again after a wait."""


_MAGIC = b"VXFP"
_FRAMING_VERSION = 1
_PREFIX = Struct(">4sBI")
"""The start of a packed frame message: the magic, the framing version, and the length of the header."""

_MAX_HEADER_BYTES = 64 * 1024

_MISSING = object()


class FeedFrame(FrozenModel):
    """The value of a frame topic: 1 camera frame as packed VXSF bytes, unopened, the state cursor it belongs to, and
    the stage position for it. ``position_um`` is ``None`` when the stage position is unknown."""

    state: StreamCursor
    position_um: StagePosition | None = None
    frame: bytes = Field(min_length=1)


class FeedMessage[T](FrozenModel):
    """A message of a feed: each topic that changed with its new value; ``None`` removes the topic. A ``full`` message
    holds every topic, and its reader starts over from it. Each kind of message has its own wire form: the form in
    which it goes on a connection."""

    cursor: StreamCursor
    sent_at_unix_us: int = Field(ge=0)
    full: bool = False
    topics: dict[str, T | None]

    @model_validator(mode="after")
    def _a_full_message_removes_nothing(self) -> Self:
        if self.full and any(value is None for value in self.topics.values()):
            raise ValueError("A full message cannot remove a topic")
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

    @abstractmethod
    def to_wire(self) -> str | bytes:
        """This message in its wire form."""

    @classmethod
    @abstractmethod
    def from_wire(cls, data: str | bytes) -> Self:
        """Read 1 message from its wire form. Raise :class:`ValueError` when ``data`` is not 1 message."""


class StateMessage(FeedMessage[JsonValue]):
    """A message of the state stream. It goes on a connection as JSON text."""

    def to_wire(self) -> str:
        """The JSON text of this message."""
        return self.model_dump_json(warnings=False)

    @classmethod
    def from_wire(cls, data: str | bytes) -> Self:
        """Read 1 message from its JSON text. Raise :class:`ValueError` when the text is not 1 message."""
        return cls.model_validate_json(data)


class FrameMessage(FeedMessage[FeedFrame]):
    """A message of the frames stream. It holds the newest frame of each topic, usually 1, and more when frames waited
    for a slow reader. It goes on a connection as a VXFP packet: the prefix, a MessagePack header, then each topic's
    frame in the order of the header's topics. A removed topic is ``None`` in the header and has no bytes."""

    def to_wire(self) -> bytes:
        """The VXFP packet of this message."""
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
    def from_wire(cls, data: str | bytes) -> Self:
        """Read 1 VXFP packet, leaving each VXSF frame unopened. Raise :class:`ValueError` when the bytes are not 1
        whole packet of that version."""
        packet = memoryview(data.encode() if isinstance(data, str) else data)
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


class FeedReader[M: FeedMessage[Any]]:
    """1 reader of a stream. At most 1 message waits for it: every message since it last took one, merged, so the
    newest value of each topic replaces older ones while the reader is busy. Its messages end after its stream closes,
    once it took the one that waits."""

    def __init__(self, message: M) -> None:
        self._message: M | None = message
        self._ended = False
        self._ready = asyncio.Event()

    def offer(self, message: M) -> None:
        """Add ``message`` to the one that waits. A message of a new stream replaces it: what waits from an older
        stream is of no use to the reader."""
        if self._message is None or self._message.cursor.stream_id != message.cursor.stream_id:
            self._message = message
        else:
            self._message = self._message.merge(message)
        self._ready.set()

    def end(self) -> None:
        """End the messages after the one that waits."""
        self._ended = True
        self._ready.set()

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> M:
        while self._message is None:
            if self._ended:
                raise StopAsyncIteration
            self._ready.clear()
            await self._ready.wait()
        message, self._message = self._message, None
        return message


class FeedStream[M: FeedMessage[Any]]:
    """1 stream of a feed: its messages, of ``message_type``, and their readers. It keeps every topic as 1 full message,
    which each new reader gets first. It is closed until its first full message: until then it refuses readers and
    drops each message that is not full. ``cap`` is the most readers; the last place is kept for a hub's uplink."""

    def __init__(self, message_type: type[M], cap: int) -> None:
        self._type = message_type
        self._cap = cap
        self._kept = self._nothing()
        self._readers: set[FeedReader[M]] = set()
        self._has_readers = Cell(False)
        self._sources = 0
        self._closed = True
        self._wire: tuple[M, str | bytes] | None = None

    @property
    def closed(self) -> bool:
        """Whether the stream refuses readers: until its first full message, and again from :meth:`close`."""
        return self._closed

    @property
    def has_readers(self) -> Readable[bool]:
        """Whether at least 1 reader is connected."""
        return self._has_readers

    @property
    def has_sources(self) -> bool:
        """Whether at least 1 source is connected (:meth:`read_from`)."""
        return self._sources > 0

    def snapshot(self) -> M:
        """Every topic as of now, as 1 full message."""
        return self._kept

    def send(self, message: M) -> None:
        """Give ``message`` to every reader. A full message replaces every topic kept and opens a closed stream. While
        the stream is closed, a message that is not full is dropped. Raise :class:`ValueError`, and give it to none,
        when a message that is not full does not come after the last one of its stream."""
        if self._closed and not message.full:
            return
        self._kept = self._kept.merge(message)
        self._closed = False
        for reader in self._readers:
            reader.offer(message)

    def start_over(self) -> None:
        """Hold no topic, in a new stream, from which each reader starts over. A closed stream opens."""
        self.send(self._nothing())

    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[FeedReader[M]]:
        """A reader of this stream, whose first message is full. Raise :class:`RuntimeError` when the stream is
        closed."""
        if self._closed:
            raise RuntimeError("the feed is closed")
        reader = FeedReader(self._kept)
        self._readers.add(reader)
        await self._has_readers.set(True)
        try:
            yield reader
        finally:
            self._readers.discard(reader)
            reader.end()
            await self._has_readers.set(bool(self._readers))

    async def write_to(self, connection: Connection) -> None:
        """Send this stream on ``connection`` until either side ends it, each message in its wire form. The first
        message is full. A closed stream, or 1 reader over the cap, closes the connection with a reason."""
        await self._write(connection, self._cap - 1)

    async def write_to_hub(self, connection: Connection) -> None:
        """Send this stream on ``connection`` as :meth:`write_to` does, in the place kept for a hub's uplink: local
        windows never shut it out."""
        await self._write(connection, self._cap)

    async def read_from(self, connection: Connection) -> None:
        """Send each message that arrives on ``connection`` into this stream, until it closes. A message that cannot be
        read, or does not follow the last one, is dropped. Several sources may be connected at once, as when a new one
        comes before an old one is found gone."""
        self._sources += 1
        try:
            async for data in connection:
                try:
                    self.send(self._type.from_wire(data))
                except ValueError as error:  # a validation error is one too
                    logger.warning("Dropped a feed message: %s", error)
        finally:
            self._sources -= 1

    async def follow(self, transport: Transport, address: str) -> None:
        """Keep this stream filled from the stream at ``address`` until cancelled: dial it and :meth:`read_from` it,
        again and again. While no connection is open, this stream is closed, so its readers wait for it. The wait
        before the next dial doubles from 0.5 s to 5 s, and starts over after a connection that stayed open 5 s."""
        first_wait_s, max_wait_s = 0.5, 5.0
        wait = first_wait_s
        loop = asyncio.get_running_loop()
        while True:
            reason, opened = "the feed closed", loop.time()
            try:
                connection = await transport.connect(address)
                try:
                    await self.read_from(connection)
                finally:
                    await connection.close()
            except ConnectionClosedError as closed:
                reason = closed.reason or reason
            except Exception as error:  # such as a source that is gone, or that answers with something else
                reason = repr(error)
            if not self._closed:
                logger.warning("Lost the feed at %s (%s); its readers wait for it", address, reason)
            self.close()
            if loop.time() - opened >= max_wait_s:
                wait = first_wait_s
            await asyncio.sleep(wait)
            wait = min(wait * 2, max_wait_s)

    def close(self) -> None:
        """The source is gone: end every reader after the message that waits for it, and accept none until the next
        full message."""
        self._closed = True
        for reader in self._readers:
            reader.end()

    async def _write(self, connection: Connection, cap: int) -> None:
        if self._closed:
            await connection.close("the feed is closed", code=FEED_CLOSED)
            return
        if len(self._readers) >= cap:
            await connection.close("Cap reached. Use a window that is already open.", code=CAP_REACHED)
            return
        async with self.connect() as reader:

            async def forward() -> None:
                async for message in reader:
                    await connection.send(self._wire_of(message))

            async def until_gone() -> None:
                async for _ in connection:  # a reader sends nothing: this waits for its close
                    pass

            tasks = [asyncio.ensure_future(forward()), asyncio.ensure_future(until_gone())]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                for result in await asyncio.gather(*tasks, return_exceptions=True):
                    if isinstance(result, Exception) and not isinstance(result, ConnectionClosedError):
                        raise result
        if self._closed:
            await connection.close("the feed is closed", code=FEED_CLOSED)

    def _nothing(self) -> M:
        """A full message with no topic, the first of a new stream."""
        cursor = StreamCursor(stream_id=uuid.uuid4().hex, seq=0)
        return self._type(cursor=cursor, sent_at_unix_us=time.time_ns() // 1_000, full=True, topics={})

    def _wire_of(self, message: M) -> str | bytes:
        """The wire form of ``message``, made once for every reader."""
        if self._wire is None or self._wire[0] is not message:
            self._wire = (message, message.to_wire())
        return self._wire[1]


class FeedRelay:
    """The 2 streams of 1 feed: :attr:`state` and :attr:`frames`. A server keeps 1 for each station and fills it from
    the station; a publisher fills its own."""

    def __init__(self) -> None:
        self.state: Final = FeedStream(StateMessage, STATE_READERS)
        self.frames: Final = FeedStream(FrameMessage, FRAME_READERS)

    def routes(self, transport: Transport, prefix: str = "") -> list[BaseRoute]:
        """The routes that give this feed to readers: its state at ``<prefix>/feed/state`` and its frames at
        ``<prefix>/feed/frames``."""
        return [
            *transport.serve(f"{prefix}/feed/state", self.state.write_to),
            *transport.serve(f"{prefix}/feed/frames", self.frames.write_to),
        ]

    def close(self) -> None:
        """The source is gone: close both streams."""
        self.state.close()
        self.frames.close()


class FeedPublisher(FeedRelay):
    """Makes the messages of 1 service from its topics, and sends them on its own streams, which are open from the
    start. Every topic gets ``prefix`` in front, such as ``stations.<id>``, unless it is ``""``."""

    def __init__(self, prefix: str) -> None:
        super().__init__()
        self._prefix = prefix
        self._models: dict[str, dict[str, object]] = {}
        self.replace({})

    def publish(self, topics: Mapping[str, JsonValue]) -> None:
        """Send the topics that changed, each with its new value. ``None`` removes a topic, and so does a number that
        JSON cannot hold (NaN or an infinity)."""
        if topics:
            self._publish(full=False, topics={self._name(topic): self._held(value) for topic, value in topics.items()})

    def publish_model(self, model: TopicModel | None, *, under: str = "") -> None:
        """Send each topic of ``model`` (:meth:`~vxlib.schema.TopicModel.model_topics`) under ``under`` whose object
        changed since the model published there last, and remove each topic that is gone. A topic compares as the same
        object first, and by value only when it is not. ``None`` removes every topic under ``under``; ``""`` is the
        top."""
        self.publish(self._model_changes(under, model))

    def publish_models(self, **models: TopicModel | None) -> None:
        """Publish related models at one feed cursor, preserving each model's topic prefix."""
        changes: dict[str, JsonValue] = {}
        for name, model in models.items():
            changes.update(self._model_changes(name, model))
        self.publish(changes)

    def _model_changes(self, under: str, model: TopicModel | None) -> dict[str, JsonValue]:
        topics = {} if model is None else model.model_topics()
        last, self._models[under] = self._models.get(under, {}), topics
        changed: dict[str, JsonValue] = {
            topic: cast("TopicModel", model).model_dump_topic(topic)
            for topic, part in topics.items()
            if (old := last.get(topic, _MISSING)) is not part and old != part
        }
        gone = dict.fromkeys(last.keys() - topics.keys())
        prefix = f"{under}." if under else ""
        return {f"{prefix}{topic}": value for topic, value in (changed | gone).items()}

    def replace(self, topics: Mapping[str, JsonValue]) -> None:
        """Send every topic as 1 full message, from which each reader starts over, and drop every frame kept."""
        self._models.clear()
        held = {self._name(topic): self._held(value) for topic, value in topics.items()}
        self._publish(full=True, topics={topic: value for topic, value in held.items() if value is not None})
        self.frames.start_over()

    def publish_frame(self, topic: str, frame: bytes, position_um: StagePosition | None) -> None:
        """Send 1 camera frame, as packed VXSF bytes, linked to the state as of now. Raise :class:`ValueError` for a
        frame with no bytes."""
        if not frame:
            raise ValueError("a frame holds at least 1 byte")
        value = FeedFrame(state=self.state.snapshot().cursor, position_um=position_um, frame=frame)
        self._send_frames(full=False, topics={self._name(topic): value})

    def remove_frames(self, topics: Iterable[str]) -> None:
        """Remove frame topics, so no reader shows their frames any longer. A topic with no frame kept is skipped."""
        kept = self.frames.snapshot().topics
        removed: dict[str, FeedFrame | None] = {name: None for name in map(self._name, topics) if name in kept}
        if removed:
            self._send_frames(full=False, topics=removed)

    def _name(self, topic: str) -> str:
        return f"{self._prefix}.{topic}" if self._prefix else topic

    @staticmethod
    def _held(value: JsonValue) -> JsonValue:
        """``value``, or ``None`` for a number that JSON cannot hold: it would be written as ``null``, which removes
        the topic at a reader, and which a reader refuses in a full message."""
        return None if isinstance(value, float) and not math.isfinite(value) else value

    def _publish(self, *, full: bool, topics: dict[str, JsonValue]) -> None:
        # Built without validation: the values are JSON already, and checking a large one again costs milliseconds.
        cursor = self.state.snapshot().cursor
        self.state.send(
            StateMessage.model_construct(
                cursor=cursor.model_copy(update={"seq": cursor.seq + 1}),
                sent_at_unix_us=time.time_ns() // 1_000,
                full=full,
                topics=topics,
            )
        )

    def _send_frames(self, *, full: bool, topics: dict[str, FeedFrame | None]) -> None:
        cursor = self.frames.snapshot().cursor
        self.frames.send(
            FrameMessage(
                cursor=cursor.model_copy(update={"seq": cursor.seq + 1}),
                sent_at_unix_us=time.time_ns() // 1_000,
                full=full,
                topics=topics,
            )
        )


__all__ = [
    "CAP_REACHED",
    "FEED_CLOSED",
    "FRAME_READERS",
    "STATE_READERS",
    "FeedFrame",
    "FeedMessage",
    "FeedPublisher",
    "FeedReader",
    "FeedRelay",
    "FeedStream",
    "FrameMessage",
    "StateMessage",
]
