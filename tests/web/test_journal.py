"""The operations journal of a service: a request with an ``Idempotency-Key`` runs 1 time."""

import asyncio
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message
from vxl_core.files import Database

from vxl.operations import OperationJournal
from vxl.station.records import RECORDS_SCHEMA
from vxl.web.journal import IDEMPOTENCY_KEY_HEADER, journaled


async def post(app: ASGIApp, key: str) -> int:
    """The status of 1 ``POST /api/people`` to ``app`` with the ``Idempotency-Key`` ``key``."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/people",
        "raw_path": b"/api/people",
        "root_path": "",
        "query_string": b"",
        "headers": [(IDEMPOTENCY_KEY_HEADER.lower().encode(), key.encode())],
        "scheme": "http",
        "server": ("test", 80),
        "client": ("127.0.0.1", 1),
        "http_version": "1.1",
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)
    return next(message["status"] for message in sent if message["type"] == "http.response.start")


async def test_2_copies_of_a_request_at_the_same_time_run_it_1_time(tmp_path: Path) -> None:
    runs = 0

    async def add(_: Request) -> JSONResponse:
        nonlocal runs
        runs += 1
        await asyncio.sleep(0.05)
        return JSONResponse({"made": runs}, status_code=201)

    journal = OperationJournal(Database(tmp_path / "records.sqlite3", RECORDS_SCHEMA))
    routes = Starlette(routes=[Route("/api/people", add, methods=["POST"])])
    app = journaled(routes, journal=journal, prefix="/api", recorded=lambda _: True)

    statuses = await asyncio.gather(post(app, "key-1"), post(app, "key-1"))

    assert runs == 1
    assert sorted(statuses) == [201, 409]
    assert await post(app, "key-1") == 201  # a later copy gets the kept answer
    assert runs == 1
