"""The records of a station as windows read them: the History routes. They read ``records.sqlite3`` read-only, in
the server: a station's own file, or the lab's copy of it."""

import asyncio
import datetime as dt
import json
import sqlite3
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from vxl_core.errors import NotFoundError, RejectedError, RequestIssueCode
from vxlib.issues import Problem, error_chain

from vxl.web.problems import ProblemDetails
from vxl.web.uplink import Page

if TYPE_CHECKING:
    from pydantic import JsonValue


_MAX_ROWS = 1000


_MAX_SEQ = 2**62
"""Above every place in the log that the database can hold."""


_LIST = (
    "SELECT id, revision, instrument, status, created_at, summary_json FROM acquisitions "
    "WHERE archived_at IS NULL AND created_at >= ? AND created_at < ? AND (created_at, id) < (?, ?)"
)


_NEWEST_FIRST = " ORDER BY created_at DESC, id DESC LIMIT ?"


_ACQUISITIONS: dict[tuple[str, ...], str] = {
    (): _LIST + _NEWEST_FIRST,
    ("status",): _LIST + " AND status = ?" + _NEWEST_FIRST,
    ("instrument",): _LIST + " AND instrument = ?" + _NEWEST_FIRST,
    ("status", "instrument"): _LIST + " AND status = ? AND instrument = ?" + _NEWEST_FIRST,
}
"""The list of acquisitions, by the filters asked for. Each is a fixed query, so each uses the index of its filters."""


class History:
    """Reads the ``records.sqlite3`` of a station, read-only, and answers as JSON under ``prefix``: its acquisitions
    and its log. Each query opens its own connection in a thread, and at most ``at_once`` run together, so a slow
    query delays only other queries. A list answers ``items`` and where the next page starts, ``null`` at the end.
    A log line has the form of the feed's ``log`` topic."""

    def __init__(self, path: Path, *, at_once: int = 4) -> None:
        self._path = path.resolve()
        self._slots = asyncio.Semaphore(at_once)

    def routes(self, prefix: str = "") -> list[Route]:
        """The routes of the acquisitions and the log, under ``prefix``."""
        return [
            Route(f"{prefix}/acquisitions", self._acquisitions),
            Route(f"{prefix}/acquisitions/{{acquisition_id}}", self._acquisition),
            Route(f"{prefix}/acquisitions/{{acquisition_id}}/log", self._acquisition_log),
            Route(f"{prefix}/logs", self._logs),
        ]

    async def _acquisitions(self, request: Request) -> Response:
        """The acquisitions that are not archived, newest first, 1 page of ``limit``. ``status``, ``instrument``,
        ``created_from`` and ``created_to`` (ISO 8601) filter them; ``cursor`` is the ``next_cursor`` of the page
        before. Each item has what the record's summary holds."""
        asked = request.query_params
        try:
            limit = self._limit(request, 50)
            created, _, last = asked.get("cursor", f"{_MAX_SEQ}:").partition(":")
            window = (
                self._micros(asked["created_from"]) if "created_from" in asked else 0,
                self._micros(asked["created_to"]) if "created_to" in asked else _MAX_SEQ,
                int(created),
                last,
            )
        except ValueError as error:  # its text says what is wrong with the query
            raise RejectedError(str(error)) from None
        filters = tuple(name for name in ("status", "instrument") if name in asked)
        query, values = _ACQUISITIONS[filters], (*window, *(asked[name] for name in filters))

        def read(connection: sqlite3.Connection) -> dict[str, Any]:
            rows = connection.execute(query, (*values, limit + 1)).fetchall()
            more, rows = len(rows) > limit, rows[:limit]
            return {
                "items": [
                    {
                        **self.loaded(row["summary_json"]),
                        "id": row["id"],
                        "revision": row["revision"],
                        "instrument": row["instrument"],
                        "status": row["status"],
                        "created_at": self.time(row["created_at"]),
                    }
                    for row in rows
                ],
                "next_cursor": f"{rows[-1]['created_at']}:{rows[-1]['id']}" if more else None,
            }

        return await self._answer(request, read)

    async def _acquisition(self, request: Request) -> Response:
        """The record of 1 acquisition as stored, with its statuses. Its revision is its tag: a request with that tag
        in ``If-None-Match`` answers ``304``."""

        def read(connection: sqlite3.Connection) -> Response | None:
            row = connection.execute(
                "SELECT acquisition_json, revision FROM acquisitions WHERE id = ? AND archived_at IS NULL",
                (request.path_params["acquisition_id"],),
            ).fetchone()
            if row is None:
                return None
            tag = f'"{row["revision"]}"'
            if request.headers.get("if-none-match") == tag:
                return Response(status_code=304, headers={"ETag": tag})
            return JSONResponse(self.loaded(row["acquisition_json"]), headers={"ETag": tag})

        return await self._answer(request, read)

    async def _acquisition_log(self, request: Request) -> Response:
        """The log lines of 1 acquisition, after ``after_seq``, in order, 1 page of ``limit``."""
        try:
            after, limit = self._after(request), self._limit(request, _MAX_ROWS)
        except ValueError as error:  # its text says what is wrong with the query
            raise RejectedError(str(error)) from None

        def read(connection: sqlite3.Connection) -> Page | None:
            window = connection.execute(
                "SELECT log_start_seq, log_end_seq FROM acquisitions WHERE id = ? AND archived_at IS NULL",
                (request.path_params["acquisition_id"],),
            ).fetchone()
            if window is None:
                return None
            if window["log_start_seq"] is None:
                return Page(table="logs", items=[], next_after_seq=None)
            through = window["log_end_seq"] if window["log_end_seq"] is not None else _MAX_SEQ
            return self.lines(connection, max(after, window["log_start_seq"]), through, limit)

        return await self._answer(request, read)

    async def _logs(self, request: Request) -> Response:
        """The station's log lines after ``after_seq``, in order: what a reader of the ``log`` topic missed."""
        try:
            after, limit = self._after(request), self._limit(request, _MAX_ROWS)
        except ValueError as error:  # its text says what is wrong with the query
            raise RejectedError(str(error)) from None
        return await self._answer(request, lambda connection: self.lines(connection, after, _MAX_SEQ, limit))

    async def _answer(self, request: Request, read: Callable[[sqlite3.Connection], Any]) -> Response:
        """The result of ``read``, as JSON unless it is an answer already; ``404`` when it finds nothing, ``503`` when
        the database cannot be read."""
        async with self._slots:
            try:
                found = await asyncio.to_thread(self._query, read)
            except sqlite3.Error as error:
                issue = Problem(
                    code=RequestIssueCode.FAILED, msg="The records cannot be read.", cause=error_chain(error)
                )
                return ProblemDetails.from_issues(HTTPStatus.SERVICE_UNAVAILABLE, [issue], request.url.path).response()
        if found is None:
            raise NotFoundError("No such acquisition.")
        if isinstance(found, Response):
            return found
        if isinstance(found, Page):
            return Response(found.model_dump_json(), media_type="application/json")
        return JSONResponse(found)

    def _query(self, read: Callable[[sqlite3.Connection], Any]) -> Any:
        connection = sqlite3.connect(f"{self._path.as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            return read(connection)
        finally:
            connection.close()

    @classmethod
    def lines(cls, connection: sqlite3.Connection, after: int, through: int, limit: int) -> Page:
        """A page of log lines, with the ``after_seq`` of the next page; ``None`` once no line is left."""
        rows = connection.execute(
            "SELECT seq, emitted_at, recorded_at, level, logger, message, node_id, attributes_json, cause_json, detail "
            "FROM logs WHERE seq > ? AND seq <= ? ORDER BY seq LIMIT ?",
            (after, through, limit + 1),
        ).fetchall()
        more, rows = len(rows) > limit, rows[:limit]
        items: list[JsonValue] = [
            {
                "seq": row["seq"],
                "emitted_at": cls.time(row["emitted_at"]),
                "recorded_at": cls.time(row["recorded_at"]),
                "level": row["level"],
                "logger": row["logger"],
                "message": row["message"],
                "node_id": row["node_id"],
                "attributes": cls.loaded(row["attributes_json"]),
                "cause": cls.loaded(row["cause_json"]),
                "detail": row["detail"],
            }
            for row in rows
        ]
        return Page(table="logs", items=items, next_after_seq=rows[-1]["seq"] if more else None)

    @staticmethod
    def loaded(text: str) -> Any:
        """Stored JSON, with ``None`` for each number that JSON cannot hold (NaN or an infinity)."""
        return json.loads(text, parse_constant=lambda _: None)

    @staticmethod
    def time(micros: int) -> str:
        """A stored time as ISO 8601 in UTC, as the feed writes times."""
        moment = dt.datetime.fromtimestamp(micros / 1_000_000, tz=dt.UTC)
        return moment.isoformat().replace("+00:00", "Z")

    @staticmethod
    def _micros(text: str) -> int:
        moment = dt.datetime.fromisoformat(text)
        if moment.tzinfo is None:
            raise ValueError(f"'{text}' has no time zone")
        return int(moment.timestamp() * 1_000_000)

    @staticmethod
    def _after(request: Request) -> int:
        after = int(request.query_params.get("after_seq", "0"))
        if not 0 <= after <= _MAX_SEQ:
            raise ValueError(f"after_seq must be between 0 and {_MAX_SEQ}")
        return after

    @staticmethod
    def _limit(request: Request, default: int) -> int:
        limit = int(request.query_params.get("limit", str(default)))
        if not 1 <= limit <= _MAX_ROWS:
            raise ValueError(f"limit must be between 1 and {_MAX_ROWS}")
        return limit


__all__ = ["History"]
