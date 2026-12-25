"""Station directories and durable delivery of people and sample registrations to the Hub."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from pydantic import BaseModel, StringConstraints
from starlette.requests import Request
from vxlib.domain.metadata import Operator
from vxlib.schema import FrozenModel, new_id
from vxlib.sqlite import Database, DatabaseSchema

from vxl_app.api.operations import (
    IDEMPOTENCY_KEY_HEADER,
    OPERATOR_HEADER,
    OPERATOR_NAME_HEADER,
    OperationRequest,
    OperationResponse,
    find_operator,
)
from vxl_app.api.problems import answer_failures
from vxl_app.db.base import now
from vxl_app.hub.db import HubReader
from vxl_app.hub.people import NewPerson
from vxl_app.hub.samples import NewSample
from vxl_app.settings import HUB_PREFIX

logger = logging.getLogger(__name__)


HUB_OUTBOX = "hub-outbox.sqlite3"
"""The file of the outbox of a station, in its folder under ``stations``."""


class RegistrationName(FrozenModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Registration(FrozenModel):
    id: str
    name: str
    registration: Literal["registered", "waiting", "syncing", "refused"]
    refusal: str | None = None


class StationPerson(_Registration):
    left_at: int | None = None
    merged_into: str | None = None


class StationSample(_Registration):
    """A sample available to a Station, or a refusal for an existing task reference."""


def queued(path: str, body: BaseModel, operator: Operator, key: str) -> OperationRequest:
    """The ``POST`` of ``body`` to the Hub route ``path``, under :data:`HUB_PREFIX`, asked for by ``operator``, as a
    row of the outbox. The hub runs it 1 time, by its ``key``."""
    headers = {
        OPERATOR_HEADER.lower(): operator.id,
        OPERATOR_NAME_HEADER.lower(): quote(operator.name),
        IDEMPOTENCY_KEY_HEADER.lower(): key,
        "content-type": "application/json",
    }
    return OperationRequest(method="POST", target=HUB_PREFIX + path, headers=headers, body=body.model_dump_json())


def _key(operation: OperationRequest) -> str:
    return operation.headers[IDEMPOTENCY_KEY_HEADER.lower()]


class StationOutbox:
    """Keep registrations on the Station until its configured Hub answers."""

    def __init__(self, station_id: str, *, hub: HubReader, outbox: Path, poll_s: float = 1.0) -> None:
        self._station_id = station_id
        self._hub = hub
        self._outbox = HubOutbox(outbox)
        self._poll_s = poll_s
        self._added = asyncio.Event()

        prefix = f"/api/stations/{station_id}"
        self.app = FastAPI(redirect_slashes=False)
        self.app.state.outbox = self
        self.app.include_router(directory, prefix=prefix)
        self.paths = {prefix + route.path for route in directory.routes if isinstance(route, APIRoute)}
        answer_failures(self.app)

    def close(self) -> None:
        """Close the outbox database. Call it last, when no other call is running."""
        self._outbox.close()

    async def send_outbox(self, to_hub: Callable[[OperationRequest], Awaitable[OperationResponse]]) -> None:
        """Send each waiting operation of the outbox to the hub with ``to_hub``, oldest first, and keep each answer.
        Then wait for a new one, or ``poll_s``, and look again. When ``to_hub`` raises, such as when the hub gives no
        answer, or the hub answers ``5xx`` or ``409`` (the same key runs now), the round stops: the operation goes
        again in the next round, and the hub runs it 1 time by its key. Runs until cancelled."""
        failing = False
        while True:
            self._added.clear()
            try:
                await self._send_waiting(to_hub)
            except Exception as error:  # anything: the loop must outlive it, and the next round sends again
                if not failing:
                    logger.warning("The outbox of station %s does not reach the hub: %r", self._station_id, error)
                failing = True
            else:
                if failing:
                    logger.info("The outbox of station %s reaches the hub again", self._station_id)
                failing = False
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._added.wait(), self._poll_s)

    async def _send_waiting(self, to_hub: Callable[[OperationRequest], Awaitable[OperationResponse]]) -> None:
        """1 round of :meth:`send_outbox`."""
        retry = False
        for operation in await asyncio.to_thread(self._outbox.waiting):
            key, answer = _key(operation), await to_hub(operation)
            if answer.status >= HTTPStatus.INTERNAL_SERVER_ERROR or answer.status == HTTPStatus.CONFLICT:
                retry = True
                continue
            await asyncio.to_thread(self._outbox.answer, key, answer)
            if answer.status >= HTTPStatus.BAD_REQUEST:
                logger.warning("The hub refused %s of station %s: %s", key, self._station_id, answer.body)

        if retry:
            raise ConnectionError("The Hub did not accept all queued registrations.")

    async def people(self) -> list[StationPerson]:
        local = await asyncio.to_thread(self._outbox.registrations, "/people", StationPerson)
        people = {person.id: person for person in local}
        for person in await self._hub.read(self._hub.people.listed):
            people[person.id] = StationPerson(
                id=person.id,
                name=person.name,
                registration="registered",
                left_at=person.left_at,
                merged_into=person.merged_into,
            )
        return sorted(people.values(), key=lambda person: (person.name.casefold(), person.id))

    async def samples(self) -> list[StationSample]:
        # Read the outbox first. A delivery in between reads is still visible exactly once.
        local = await asyncio.to_thread(self._outbox.registrations, "/samples", StationSample)
        known = await self._hub.read(self._hub.samples.directory)
        samples = {sample.id: sample for sample in local if sample.id not in known}
        for key, name in known.items():
            if name is not None:
                samples[key] = StationSample(id=key, name=name, registration="registered")
        return sorted(samples.values(), key=lambda sample: (sample.name.casefold(), sample.id))

    async def register(self, body: NewPerson | NewSample, operator: Operator) -> None:
        path = "/people" if isinstance(body, NewPerson) else "/samples"
        operation = queued(path, body, operator, new_id())
        await asyncio.to_thread(self._outbox.add, operation)
        self._added.set()


directory = APIRouter()


def _outbox(request: Request) -> StationOutbox:
    return request.app.state.outbox


type Outbox = Annotated[StationOutbox, Depends(_outbox)]
type By = Annotated[Operator, Depends(find_operator)]


@directory.get("/people", operation_id="stationPeople.list")
async def people(outbox: Outbox) -> list[StationPerson]:
    return await outbox.people()


@directory.post("/people", operation_id="stationPeople.create", status_code=HTTPStatus.ACCEPTED)
async def register_person(outbox: Outbox, by: By, registration: RegistrationName) -> StationPerson:
    person = NewPerson(name=registration.name)
    await outbox.register(person, by)
    return StationPerson(id=person.id, name=person.name, registration="waiting")


@directory.get("/samples", operation_id="stationSamples.list")
async def samples(outbox: Outbox) -> list[StationSample]:
    return await outbox.samples()


@directory.post("/samples", operation_id="stationSamples.create", status_code=HTTPStatus.ACCEPTED)
async def register_sample(outbox: Outbox, by: By, registration: RegistrationName) -> StationSample:
    sample = NewSample(name=registration.name)
    await outbox.register(sample, by)
    return StationSample(id=sample.id, name=sample.name, registration="waiting")


HUB_OUTBOX_SQL = """
-- 1 row per operation that the station asks of its hub's routes, sent in the order of seq. The hub runs each 1 time,
-- by its idempotency_key; a refusal keeps its problem on the row.
CREATE TABLE hub_outbox (
    seq INTEGER PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    operation_json TEXT NOT NULL CHECK (json_valid(operation_json)),
    state TEXT NOT NULL CHECK (state IN ('waiting', 'applied', 'refused')),
    created_at INTEGER NOT NULL,
    answered_at INTEGER,
    problem_json TEXT CHECK (problem_json IS NULL OR json_valid(problem_json))
) STRICT;
CREATE INDEX hub_outbox_waiting ON hub_outbox(seq) WHERE state = 'waiting';
"""
"""The outbox of a station: its own file, which only the station's server writes."""


HUB_OUTBOX_SCHEMA = DatabaseSchema(
    application_id=0x56584C51,  # ASCII "VXLQ"
    sql=HUB_OUTBOX_SQL,
)


class HubOutbox:
    """The Station's queue of registrations and the Hub's answers, independent of replication."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._database = Database(path, HUB_OUTBOX_SCHEMA)

    def close(self) -> None:
        """Close the file. Call it last, when no other call is running."""
        self._database.close()

    def add(self, operation: OperationRequest) -> None:
        """Queue a registration once, keeping any answer already recorded for its key."""
        self._database.execute(
            "INSERT INTO hub_outbox (idempotency_key, operation_json, state, created_at) "
            "VALUES (?, ?, 'waiting', ?) ON CONFLICT (idempotency_key) DO NOTHING",
            (_key(operation), operation.model_dump_json(), now()),
        )

    def waiting(self) -> list[OperationRequest]:
        """Each operation that waits, oldest first."""
        rows = self._database.query(
            dict[str, Any],
            "SELECT operation_json FROM hub_outbox WHERE state = 'waiting' ORDER BY seq",
        )
        return [OperationRequest.model_validate_json(row["operation_json"]) for row in rows]

    def registrations[T: _Registration](self, path: str, model: type[T]) -> list[T]:
        """Project only the fields a picker needs, including accepted rows awaiting replication."""
        return self._database.query(
            model,
            """SELECT (operation_json ->> '$.body') ->> '$.id' AS id,
                      (operation_json ->> '$.body') ->> '$.name' AS name,
                      CASE state WHEN 'applied' THEN 'syncing' ELSE state END AS registration,
                      CASE WHEN json_valid(problem_json) THEN problem_json ->> '$.detail' END AS refusal
               FROM hub_outbox WHERE operation_json ->> '$.target'=? ORDER BY seq""",
            (HUB_PREFIX + path,),
        )

    def answer(self, key: str, answer: OperationResponse) -> bool:
        """Keep the hub's answer to the waiting operation ``key``: applied below ``400``, else refused, with its
        problem. ``False`` when no such operation waits, such as for an answer that came twice."""
        refused = answer.status >= HTTPStatus.BAD_REQUEST
        content_type = answer.headers.get("content-type", "").partition(";")[0]
        problem = answer.body if refused and content_type == "application/problem+json" else None
        changed = self._database.execute(
            "UPDATE hub_outbox SET state = ?, problem_json = ?, answered_at = ? "
            "WHERE idempotency_key = ? AND state = 'waiting'",
            ("refused" if refused else "applied", problem, now(), key),
        )
        return changed == 1


__all__ = [
    "HUB_OUTBOX",
    "HUB_OUTBOX_SCHEMA",
    "HUB_OUTBOX_SQL",
    "HubOutbox",
    "StationOutbox",
    "directory",
    "queued",
]
