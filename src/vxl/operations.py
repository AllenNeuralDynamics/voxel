"""The operations that windows and stations ask of a station or of the lab: who asked, with which request, and the
answer, kept as rows of a journal. A station's records and a lab's records each keep 1; a station's rows are copied to
the lab. :mod:`vxl.web.journal` writes the row of each call of a service."""

from __future__ import annotations

import asyncio
import getpass
import json
import logging
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING

from vxl_core.acquisition import Operator
from vxl_core.errors import RequestIssueCode
from vxlib.issues import Problem

from vxl.replication import next_change, now
from vxl.web.problems import ProblemDetails

if TYPE_CHECKING:
    from pydantic import JsonValue
    from vxl_core.files import Database


logger = logging.getLogger(__name__)


OPERATIONS_SQL = """
-- 1 row per operation: written when it starts, and again when it ends. request_id is the Idempotency-Key that the
-- caller gave, so a repeat gets the first answer; station_id is the station whose outbox sent it, at the lab.
CREATE TABLE operations (
    seq INTEGER PRIMARY KEY,
    change_seq INTEGER NOT NULL UNIQUE,
    request_id TEXT UNIQUE,
    station_id TEXT,
    operator_id TEXT NOT NULL,
    operator_name TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    body_json TEXT,
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    status INTEGER,
    result_json TEXT
) STRICT;
"""
"""The journal of operations, the same in a station's records and in the lab's."""


def computer_operator() -> Operator:
    """The operator of a call that names no person: the computer's user, as ``computer:<user>``."""
    user = getpass.getuser()
    return Operator(id=f"computer:{user}", name=user)


class OperationJournal:
    """Keeps 1 row per operation, written when it starts and again when it ends. The rows are written in order on 1
    worker thread, so an operation never waits for the disk. A write that fails is logged, never raised."""

    def __init__(self, database: Database) -> None:
        self._database = database
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="operations")
        self._since = now()

    def start(
        self,
        operator: Operator,
        method: str,
        path: str,
        body: JsonValue,
        request_id: str | None,
        station_id: str | None,
    ) -> Future[int]:
        """Write the start of an operation: ``request_id`` is the caller's ``Idempotency-Key``, and ``station_id``
        the station whose outbox sent it, each ``None`` when there is none. Give back its ``seq``, once written."""
        started_at = now()
        row = (request_id, station_id, operator.id, operator.name, method, path, _dumped(body), started_at)
        return self._worker.submit(self._insert, row)

    def end(self, started: Future[int], status: int, result: JsonValue) -> None:
        """Write the end of the operation that :meth:`start` gave ``started`` for."""
        ended_at = now()
        self._worker.submit(self._update, started, status, result, ended_at)

    def answer(self, request_id: str) -> tuple[int, str | None] | None:
        """The status and the kept answer of the ended operation with ``request_id``; ``None`` when there is none.
        It waits for the rows asked for so far."""
        return self._worker.submit(self._answer, request_id).result()

    async def interrupt_open(self) -> int:
        """End each operation that an earlier run left open: the process stopped during it. Its status is 500.
        Operations of this run are left alone. Give back how many ended."""
        return await asyncio.wrap_future(self._worker.submit(self._interrupt))

    def flush(self) -> None:
        """Wait until every row asked for so far is written."""
        self._worker.submit(lambda: None).result()

    def _insert(self, row: tuple[object, ...]) -> int:
        try:
            with self._database.transaction() as connection:
                cursor = connection.execute(
                    "INSERT INTO operations (change_seq, request_id, station_id, operator_id, operator_name, method, "
                    "path, body_json, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (next_change(connection), *row),
                )
                return cursor.lastrowid or 0
        except Exception:
            logger.exception("The start of operation %s %s could not be kept", row[4], row[5])
            return 0

    def _update(self, started: Future[int], status: int, result: JsonValue, ended_at: int) -> None:
        seq = started.result()  # written already: the worker runs 1 call at a time, in order
        if seq == 0:
            return
        try:
            with self._database.transaction() as connection:
                connection.execute(
                    "UPDATE operations SET change_seq = ?, ended_at = ?, status = ?, result_json = ? WHERE seq = ?",
                    (next_change(connection), ended_at, status, _dumped(result), seq),
                )
        except Exception:
            logger.exception("The end of operation %d could not be kept", seq)

    def _answer(self, request_id: str) -> tuple[int, str | None] | None:
        with self._database.transaction() as connection:
            row = connection.execute(
                "SELECT status, result_json FROM operations WHERE request_id = ? AND ended_at IS NOT NULL",
                (request_id,),
            ).fetchone()
        return None if row is None else (int(row[0]), row[1])

    def _interrupt(self) -> int:
        ended_at = now()
        stopped = Problem(code=RequestIssueCode.FAILED, msg="The process stopped during the operation.")
        with self._database.transaction() as connection:
            opened = connection.execute(
                "SELECT seq, path FROM operations WHERE ended_at IS NULL AND started_at < ? ORDER BY seq",
                (self._since,),
            ).fetchall()
            for seq, path in opened:
                result = ProblemDetails.from_issues(500, [stopped], path).model_dump_json(exclude_none=True)
                connection.execute(
                    "UPDATE operations SET change_seq = ?, ended_at = ?, status = 500, result_json = ? WHERE seq = ?",
                    (next_change(connection), ended_at, result, seq),
                )
        return len(opened)


def _dumped(value: JsonValue) -> str | None:
    return None if value is None else json.dumps(value)


__all__ = ["OPERATIONS_SQL", "OperationJournal", "computer_operator"]
