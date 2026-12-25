"""Operations: the requests that windows and stations make of a station or of the hub. :func:`find_operator` reads
who asked, :class:`OperationJournal` keeps each call of a service in the operations of its records file
(:class:`~vxl_app.db.base.Operations`), and an operation (:class:`OperationRequest`) is a window's HTTP request,
passed on to another server as it came, with its answer."""

from __future__ import annotations

import asyncio
import getpass
import json
import logging
from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self, cast
from urllib.parse import quote, unquote

from fastapi import Depends
from pydantic import Field, TypeAdapter, ValidationError
from starlette.requests import Request
from starlette.responses import Response
from vxlib.domain.metadata import Operator, OperatorId
from vxlib.issues import BusyError, Problem, RejectedError, RequestIssueCode
from vxlib.schema import FrozenModel

from vxl_app.api.problems import ProblemDetails

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from vxl_app.db.base import OperationEntry, Operations, Records


logger = logging.getLogger(__name__)


_OPERATOR_ID: TypeAdapter[str] = TypeAdapter(OperatorId)


KEPT_RESULT_BYTES = 64 * 1024
"""The largest answer that an operation's row keeps."""


type Method = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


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
"""The header that names the station whose outbox sent a request to the hub."""


PASSED_HEADERS = frozenset(
    {
        "allow",
        "content-type",
        "etag",
        "if-match",
        "if-none-match",
        "idempotency-key",
        "location",
        "vxl-feed-cursor",
        "vxl-operator",
        "vxl-operator-name",
    }
)
"""The headers an operation and its answer keep, by their lowercase names. Every other header describes 1 connection
or 1 server, so it is not passed on."""


class OperationRequest(FrozenModel):
    """1 operation for another server: a window's HTTP request, without what describes 1 connection. ``target`` is the
    path, with its query, as sent. ``body`` is the request's text, empty for none."""

    kind: Literal["operation_request"] = "operation_request"
    method: Method
    target: str = Field(min_length=1)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""

    @classmethod
    async def from_request(cls, request: Request) -> Self:
        """Preserve the original path, query and permitted headers when forwarding a request."""
        try:
            body = (await request.body()).decode()
        except UnicodeDecodeError:
            raise RejectedError("The body is not UTF-8 text.") from None
        scope = request.scope
        target = (scope.get("raw_path") or quote(scope["path"]).encode()).decode("latin-1")
        if scope["query_string"]:
            target += "?" + scope["query_string"].decode("latin-1")
        headers = {name: value for name, value in request.headers.items() if name in PASSED_HEADERS}
        return cls(method=cast("Method", request.method), target=target, headers=headers, body=body)

    async def answer(self, app: ASGIApp, root_path: str = "") -> OperationResponse:
        """Answer this operation with ``app``, in this process. ``root_path`` is where ``app`` is mounted."""
        path, _, query = self.target.partition("?")
        body = self.body.encode()
        headers = [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in self.headers.items()]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": self.method,
            "scheme": "http",
            "path": unquote(path),
            "raw_path": path.encode("latin-1"),
            "query_string": query.encode("latin-1"),
            "root_path": root_path,
            "headers": [*headers, (b"content-length", str(len(body)).encode())],
            "client": None,
            "server": None,
        }
        status = HTTPStatus.INTERNAL_SERVER_ERROR.value
        answer_headers: dict[str, str] = {}
        chunks: list[bytes] = []

        async def send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                for name, value in message.get("headers", []):
                    answer_headers[name.decode("latin-1").lower()] = value.decode("latin-1")
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await app(scope, replay_body(body), send)
        passed = {name: value for name, value in answer_headers.items() if name in PASSED_HEADERS}
        text = b"".join(chunks).decode(errors="replace")
        return OperationResponse(status=status, headers=passed, body=text)


class OperationResponse(FrozenModel):
    """The answer to an :class:`OperationRequest`: its HTTP status, the headers of :data:`PASSED_HEADERS` and the text
    of its body."""

    kind: Literal["operation_response"] = "operation_response"
    status: int = Field(ge=100, le=599)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""

    def response(self) -> Response:
        return Response(self.body.encode(), status_code=self.status, headers=self.headers)


def computer_operator() -> Operator:
    """The operator of a call that names no person: the computer's user, as ``computer:<user>``."""
    user = getpass.getuser()
    return Operator(id=f"computer:{user}", name=user)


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


def interrupt_open(operations: Operations) -> int:
    """Record an interrupted response for each unfinished request from an earlier run, in one write transaction."""
    opened = operations.unfinished()
    stopped = Problem(code=RequestIssueCode.FAILED, msg="The process stopped during the operation.")
    for entry in opened:
        result = ProblemDetails.from_issues(HTTPStatus.INTERNAL_SERVER_ERROR, [stopped], entry.path)
        operations.end(entry.seq, result.status, result.model_dump(mode="json", exclude_none=True))
    return len(opened)


def _replay(entry: OperationEntry) -> Response:
    result = None if entry.result is None else json.dumps(entry.result)
    media = None if result is None else "application/json"
    return Response(result, status_code=entry.status or 500, media_type=media)


class OperationJournal:
    """Keeps each operation of an app in the operations of ``records`` (:class:`~vxl_app.db.base.Operations`): who
    asked, and how it ended. A write that fails is logged, and the operation runs on without its row."""

    def __init__(self, records: Records) -> None:
        self._records = records
        self._running: set[str] = set()

    async def _begin(
        self,
        request: Request,
        path: str,
        key: str | None,
        operator: Operator,
        body: bytes,
        retry_creates: tuple[str, ...],
    ) -> int | Response | None:
        """Start a journal entry or reply from an earlier call with the same key."""
        operations = self._records.operations
        station_id = request.headers.get(STATION_ID_HEADER) or None
        kept = await self._records.read(operations.answered, key) if key else None
        if kept is None:
            seq = await self._keep(operations.start, operator, request.method, path, _json(body), key, station_id)
        elif (
            kept.status
            and kept.status >= 500
            and path in retry_creates
            and request.method == kept.method == "POST"
            and path == kept.path
            and station_id
            and station_id == kept.station_id
            and operator.id == kept.operator_id
            and isinstance(kept.body, dict)
            and kept.body.get("id")
            and kept.body == _json(body)
        ):
            # These registrations reconcile by permanent ID even when the original reply was lost.
            seq = kept.seq
        else:
            return _replay(kept)
        return seq

    def wrap(
        self, app: ASGIApp, *, prefix: str, recorded: Callable[[str], bool], retry_creates: tuple[str, ...] = ()
    ) -> ASGIApp:
        """``app``, keeping each request that is not a read. The operator is in ``request.state.operator`` for the
        routes. Only a path under ``prefix`` for which ``recorded`` is true is kept: others copy data, and no person
        asked for them.

        A request with an ``Idempotency-Key`` header runs 1 time: the same key again gets the kept answer of the first,
        and ``409`` while the first still runs. ``Vxl-Station-Id`` names the station whose outbox sent it."""

        async def run(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
                await app(scope, receive, send)
                return
            request = Request(scope, receive)
            body = await request.body()
            try:
                operator = find_operator(request)
            except RejectedError as error:
                await ProblemDetails.of(error, request.url.path).response()(scope, receive, send)
                return
            request.state.operator = operator
            path = request.url.path.removeprefix(prefix) or "/"
            if not recorded(path):
                await app(scope, replay_body(body), send)
                return
            key = request.headers.get(IDEMPOTENCY_KEY_HEADER) or None
            if key is not None:
                if key in self._running:
                    running_now = BusyError(f"The request {key} runs now.")
                    await ProblemDetails.of(running_now, request.url.path).response()(scope, receive, send)
                    return
                self._running.add(key)  # before the wait below, so a copy that comes meanwhile gets 409
            try:
                operations = self._records.operations
                seq = await self._begin(request, path, key, operator, body, retry_creates)
                if isinstance(seq, Response):
                    await seq(scope, receive, send)
                    return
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
                    problem = ProblemDetails.of(failed, request.url.path).model_dump(mode="json", exclude_none=True)
                    if seq is not None:
                        await asyncio.shield(self._keep(operations.end, seq, 500, problem))
                    raise
                if seq is not None:
                    kept_answer = _json(bytes(answer)) if len(answer) <= KEPT_RESULT_BYTES else None
                    await self._keep(operations.end, seq, status, kept_answer)
            finally:
                self._running.discard(key or "")

        return run

    async def _keep[*A, T](self, change: Callable[[*A], T], *args: *A) -> T | None:
        """Run ``change`` on the records; ``None`` when it fails, which is logged."""
        try:
            return await self._records.write(change, *args)
        except Exception:
            logger.exception("An operation could not be kept")
            return None


def _by(request: Request) -> str:
    return request.state.operator.id


type By = Annotated[str, Depends(_by)]
"""The id of who asked for a request of a route of an app that an :class:`OperationJournal` wraps."""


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


__all__ = [
    "IDEMPOTENCY_KEY_HEADER",
    "KEPT_RESULT_BYTES",
    "OPERATOR_HEADER",
    "OPERATOR_NAME_HEADER",
    "PASSED_HEADERS",
    "STATION_ID_HEADER",
    "By",
    "Method",
    "OperationJournal",
    "OperationRequest",
    "OperationResponse",
    "computer_operator",
    "find_operator",
    "interrupt_open",
    "replay_body",
]
