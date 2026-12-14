"""The web side of the operations journal: each call of a service that is not a read becomes a row of the
:class:`~vxl.operations.OperationJournal`, with who asked. :func:`journaled` wraps a service's app, and
:func:`find_operator` reads who asked from the ``Vxl-Operator`` headers, which windows and stations send."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from pydantic import TypeAdapter, ValidationError
from starlette.requests import Request
from starlette.responses import Response
from vxl_core.acquisition import Operator, OperatorId
from vxl_core.errors import BusyError, RejectedError

from vxl.operations import computer_operator
from vxl.web.problems import ProblemDetails

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from vxl.operations import OperationJournal


_OPERATOR_ID: TypeAdapter[str] = TypeAdapter(OperatorId)


KEPT_RESULT_BYTES = 64 * 1024
"""The largest answer that an operation's row keeps."""


def find_operator(request: Request) -> Operator:
    """Who asked for ``request``: the operator whose id is in its ``Vxl-Operator`` header (a person, or the user of a
    station's computer), with the name in ``Vxl-Operator-Name``. Without the header, this computer's user. Raise
    :class:`RejectedError` for an id that is not an operator id, or an id with no name."""
    written = request.headers.get(OPERATOR_HEADER, "").strip()
    if not written:
        return computer_operator()
    name = unquote(request.headers.get(OPERATOR_NAME_HEADER, "")).strip()
    if not name:
        raise RejectedError(f"{OPERATOR_HEADER} is given without {OPERATOR_NAME_HEADER}.")
    try:
        operator_id = _OPERATOR_ID.validate_python(written)
    except ValidationError:
        raise RejectedError(f"{OPERATOR_HEADER} is not an operator id: {written}.") from None
    return Operator(id=operator_id, name=name)


def journaled(app: ASGIApp, *, journal: OperationJournal, prefix: str, recorded: Callable[[str], bool]) -> ASGIApp:
    """``app``, keeping each request that is not a read as a row of ``journal``: who asked, and how it ended. The
    operator is in ``request.state.operator`` for the routes. Only a path under ``prefix`` for which ``recorded`` is
    true gets a row: others copy data, and no person asked for them.

    A request with an ``Idempotency-Key`` header runs 1 time: the same key again gets the kept answer of the first,
    and ``409`` while the first still runs. ``Vxl-Station-Id`` names the station whose outbox sent it."""
    running: set[str] = set()

    async def run(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await app(scope, receive, send)
            return
        request = Request(scope, receive)
        body = await request.body()
        try:
            operator = find_operator(request)
        except RejectedError as error:
            await ProblemDetails.from_error(error, request.url.path).response()(scope, receive, send)
            return
        request.state.operator = operator
        path = request.url.path.removeprefix(prefix) or "/"
        if not recorded(path):
            await app(scope, replay_body(body), send)
            return
        key = request.headers.get(IDEMPOTENCY_KEY_HEADER) or None
        if key is not None:
            if key in running:
                running_now = BusyError(f"The request {key} runs now.")
                await ProblemDetails.from_error(running_now, request.url.path).response()(scope, receive, send)
                return
            running.add(key)  # before the wait below, so a copy that comes meanwhile gets 409
        try:
            if key is not None and (kept := await asyncio.to_thread(journal.answer, key)) is not None:
                status, result = kept
                media = "application/json" if result is not None else None
                await Response(result, status_code=status, media_type=media)(scope, receive, send)
                return
            started = journal.start(
                operator, request.method, path, _json(body), key, request.headers.get(STATION_ID_HEADER) or None
            )
            status = 500
            answer = bytearray()

            async def watch(message: Message) -> None:
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                elif message["type"] == "http.response.body" and len(answer) <= KEPT_RESULT_BYTES:
                    answer.extend(message.get("body", b""))
                await send(message)

            try:
                await app(scope, replay_body(body), watch)
            except BaseException as error:
                failed = error if isinstance(error, Exception) else RuntimeError("The request was stopped.")
                journal.end(started, 500, ProblemDetails.from_error(failed, request.url.path).model_dump(mode="json"))
                raise
            journal.end(started, status, _json(bytes(answer)) if len(answer) <= KEPT_RESULT_BYTES else None)
        finally:
            running.discard(key or "")

    return run


def replay_body(body: bytes) -> Receive:
    """A ``receive`` that gives ``body``, which was read already, again."""

    async def replay() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    return replay


def _json(body: bytes) -> Any:
    """The JSON in ``body``; ``None`` when it is empty or not JSON."""
    try:
        return json.loads(body) if body else None
    except ValueError:
        return None


OPERATOR_HEADER = "Vxl-Operator"
"""The header that names who asked for an operation: the id of a person. A service takes a call without it as from
the computer's user."""


OPERATOR_NAME_HEADER = "Vxl-Operator-Name"
"""The name of the person of :data:`OPERATOR_HEADER`, percent-encoded as headers need. A service keeps it with each
operation as the name of who asked; it looks up no person."""


IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
"""The header that makes a request run 1 time: the same key again gets the answer of the first. A station's outbox
sends the request id of each request in it (IETF draft-ietf-httpapi-idempotency-key-header)."""


STATION_ID_HEADER = "Vxl-Station-Id"
"""The header that names the station whose outbox sent a request to the lab."""


__all__ = [
    "IDEMPOTENCY_KEY_HEADER",
    "KEPT_RESULT_BYTES",
    "OPERATOR_HEADER",
    "OPERATOR_NAME_HEADER",
    "STATION_ID_HEADER",
    "find_operator",
    "journaled",
    "replay_body",
]
