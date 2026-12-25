"""The promises of every transport, checked on each: the in-process one and WebSocket."""

import asyncio
from collections.abc import AsyncIterator

import pytest
from starlette.applications import Starlette
from vxl_app.api.transport import (
    Connection,
    ConnectionClosedError,
    Listener,
    MemoryTransport,
    Transport,
    WebSocketTransport,
)


async def _echo(connection: Connection) -> None:
    async for message in connection:
        await connection.send(message)


async def _refuse(connection: Connection) -> None:
    await connection.close("Cap reached.", code=1013)


async def _never_read(_: Connection) -> None:
    await asyncio.sleep(1.5)  # longer than the test sends; then the connection closes, so the test's close returns


_HANDLERS = {"/echo": _echo, "/refuse": _refuse, "/never-read": _never_read}


@pytest.fixture(params=["memory", "websocket"])
async def served(request: pytest.FixtureRequest) -> AsyncIterator[tuple[Transport, str]]:
    """A transport and the base address of the paths it serves."""
    if request.param == "memory":
        memory = MemoryTransport()
        for path, handler in _HANDLERS.items():
            memory.serve(path, handler)
        yield memory, "memory:"
        return
    websocket = WebSocketTransport()
    routes = [route for path, handler in _HANDLERS.items() for route in websocket.serve(path, handler)]
    async with Listener(Starlette(routes=routes)) as listener:
        yield websocket, f"http://127.0.0.1:{listener.port}"


async def test_messages_arrive_whole_and_in_order(served: tuple[Transport, str]) -> None:
    transport, base = served
    sent = ["a", b"\x00\x01", "c" * 100_000, b"z"]

    async with asyncio.timeout(5):
        connection = await transport.connect(f"{base}/echo")
        for message in sent:
            await connection.send(message)
        received = [await connection.receive() for _ in sent]
        await connection.close()

    assert received == sent


async def test_a_close_carries_its_reason_and_code(served: tuple[Transport, str]) -> None:
    transport, base = served
    connection = await transport.connect(f"{base}/refuse")

    with pytest.raises(ConnectionClosedError) as closed:
        await asyncio.wait_for(connection.receive(), 5)

    assert (closed.value.code, closed.value.reason) == (1013, "Cap reached.")


async def test_a_reader_that_does_not_read_makes_the_sender_wait(served: tuple[Transport, str]) -> None:
    transport, base = served
    connection = await transport.connect(f"{base}/never-read")

    async def fill() -> None:
        while True:
            await connection.send(b"x" * 65536)

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(fill(), 1)
    await connection.close()
