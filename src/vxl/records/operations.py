"""The operations that windows ask of the station, kept as rows that the lab can copy."""

from __future__ import annotations

import asyncio
import datetime as dt
import getpass
import json
import logging
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING, Annotated

from pydantic import Field, JsonValue
from vxlib.schema import FrozenModel

from .logs import unix_time_us

if TYPE_CHECKING:
    from ._database import Database

logger = logging.getLogger(__name__)

OperatorId = Annotated[str, Field(pattern=r"^(local|lab):.+$")]
"""Who asked for an operation: a stable id, never a display name. ``local:<name>`` for a person at the station,
``lab:<id>`` for a person that the lab knows."""


class Operator(FrozenModel):
    """Who asked for an operation: the stable ``id``, and the ``name`` that a person reads."""

    id: OperatorId
    name: str = Field(min_length=1)


def local_operator() -> Operator:
    """The operator of a call that names none: the computer's user, as ``local:<user>``."""
    user = getpass.getuser()
    return Operator(id=f"local:{user}", name=user)


class OperationJournal:
    """Keeps 1 row per operation, written when it starts and again when it ends. The rows are written in order on 1
    worker thread, so an operation never waits for the disk. A write that fails is logged, never raised."""

    def __init__(self, database: Database) -> None:
        self._database = database
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="operations")
        self._since_us = unix_time_us(dt.datetime.now(tz=dt.UTC))

    def start(self, operator: str, method: str, path: str, body: JsonValue) -> Future[int]:
        """Write the start of an operation. Give back its ``seq``, once written."""
        started_at_us = unix_time_us(dt.datetime.now(tz=dt.UTC))
        return self._worker.submit(self._insert, operator, method, path, body, started_at_us)

    def end(self, started: Future[int], status: int, result: JsonValue) -> None:
        """Write the end of the operation that :meth:`start` gave ``started`` for."""
        ended_at_us = unix_time_us(dt.datetime.now(tz=dt.UTC))
        self._worker.submit(self._update, started, status, result, ended_at_us)

    async def interrupt_open(self) -> int:
        """End each operation that an earlier run of the station left open: the station stopped during it. Its
        status is 500. Operations of this run are left alone. Give back how many ended."""
        return await asyncio.wrap_future(self._worker.submit(self._interrupt))

    def flush(self) -> None:
        """Wait until every row asked for so far is written."""
        self._worker.submit(lambda: None).result()

    def _insert(self, operator: str, method: str, path: str, body: JsonValue, started_at_us: int) -> int:
        try:
            with self._database.transaction() as connection:
                change = self._database.next_change(connection)
                cursor = connection.execute(
                    "INSERT INTO operations (change_seq, operator, method, path, body_json, started_at_us) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (change, operator, method, path, _dumped(body), started_at_us),
                )
                return cursor.lastrowid or 0
        except Exception:
            logger.exception("The start of operation %s %s could not be kept", method, path)
            return 0

    def _update(self, started: Future[int], status: int, result: JsonValue, ended_at_us: int) -> None:
        seq = started.result()  # written already: the worker runs 1 call at a time, in order
        if seq == 0:
            return
        try:
            with self._database.transaction() as connection:
                change = self._database.next_change(connection)
                connection.execute(
                    "UPDATE operations SET change_seq = ?, ended_at_us = ?, status = ?, result_json = ? WHERE seq = ?",
                    (change, ended_at_us, status, _dumped(result), seq),
                )
        except Exception:
            logger.exception("The end of operation %d could not be kept", seq)

    def _interrupt(self) -> int:
        ended_at_us = unix_time_us(dt.datetime.now(tz=dt.UTC))
        result = json.dumps({"error": "The station stopped during the operation."})
        with self._database.transaction() as connection:
            open_seqs = [
                int(row[0])
                for row in connection.execute(
                    "SELECT seq FROM operations WHERE ended_at_us IS NULL AND started_at_us < ? ORDER BY seq",
                    (self._since_us,),
                )
            ]
            for seq in open_seqs:
                connection.execute(
                    "UPDATE operations SET change_seq = ?, ended_at_us = ?, status = 500, result_json = ? "
                    "WHERE seq = ?",
                    (self._database.next_change(connection), ended_at_us, result, seq),
                )
        return len(open_seqs)


def _dumped(value: JsonValue) -> str | None:
    return None if value is None else json.dumps(value)
