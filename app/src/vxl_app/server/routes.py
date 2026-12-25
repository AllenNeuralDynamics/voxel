"""Station and acquisition routes served directly by this computer, followed by the Station proxy."""

import asyncio
import base64
import hashlib
import sqlite3
from collections.abc import Awaitable
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, TypeAdapter
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import BaseRoute
from vxlib.domain.acquisition import Acquisition, AcquisitionReport, AcquisitionStatus, AcquisitionTask
from vxlib.domain.metadata import SampleChoice
from vxlib.issues import NotFoundError, Problem, RejectedError, RequestIssueCode, error_chain

from vxl_app.api.operations import OperationRequest
from vxl_app.api.problems import PROBLEM_RESPONSES, ProblemDetails
from vxl_app.api.transport import Caller, Connection, Transport
from vxl_app.db.base import now
from vxl_app.hub.procedures import Procedure
from vxl_app.server.history import AcquisitionQuery, Cursor, LogPage
from vxl_app.server.stations import ListedStation, StationClient, Stations
from vxl_app.settings import UplinkIssueCode

router = APIRouter(prefix="/api", responses=PROBLEM_RESPONSES, redirect_slashes=False)
STATION_PREFIX = router.prefix + "/stations/{station_id}"


def get_stations(request: Request) -> Stations:
    return request.app.state.stations


type ServedStations = Annotated[Stations, Depends(get_stations)]


MAX_LOG_LINES = 1000
AfterSeq = Annotated[int, Query(ge=0, le=2**62)]
LogLimit = Annotated[int, Query(ge=1, le=MAX_LOG_LINES)]


async def acquisition_owner(acquisition_id: str, stations: ServedStations) -> StationClient:
    """A Station can serve its own acquisition before the Hub has indexed it."""
    owner = await stations.hub.read(stations.hub.acquisitions.station, acquisition_id)
    if stations.local and (owner is None or owner == stations.local.id):
        return stations.local
    if owner and (resolved := await stations.find(owner)):
        return resolved
    raise NotFoundError(f"Acquisition {acquisition_id} is unavailable here.")


async def history_response(
    request: Request, station: StationClient, query: Awaitable[dict[str, Any] | LogPage | None]
) -> Response:
    """Read one snapshot and translate unavailable records into HTTP errors."""
    try:
        found = await query
    except (OSError, sqlite3.Error) as error:
        issue = Problem(code=RequestIssueCode.FAILED, msg="The records cannot be read.", cause=error_chain(error))
        return ProblemDetails.from_issues(HTTPStatus.SERVICE_UNAVAILABLE, [issue], request.url.path).response()
    if found is None:
        raise NotFoundError("No such acquisition.")
    if isinstance(found, LogPage):
        return Response(found.model_dump_json(), media_type="application/json")
    tag = f'"{found["revision"]}"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    return await asyncio.to_thread(_acquisition_response, station.id, found, tag)


async def get_station(station_id: str, stations: ServedStations) -> StationClient:
    return await stations.get(station_id)


type AcquisitionOwner = Annotated[StationClient, Depends(acquisition_owner)]


# === Acquisitions ===


class AcquisitionSummary(BaseModel):
    id: str
    revision: int
    station_id: str
    instrument: str
    instrument_name: str | None
    status: AcquisitionStatus
    name: str | None
    folder: str
    created_at: str
    started_at: str | None
    ended_at: str | None
    operator: str
    operator_id: str
    tasks: list[str]
    samples: list[SampleChoice]
    visits: int
    completed: int


class AcquisitionPage(BaseModel):
    items: list[AcquisitionSummary]
    next_cursor: str | None
    total: int


class AcquisitionDetail(BaseModel):
    station_id: str
    acquisition: Acquisition
    report: AcquisitionReport
    tasks: list[AcquisitionTask]
    instrument_name: str | None


_CURSOR = TypeAdapter(tuple[str, int, Cursor])


@router.get("/acquisitions", operation_id="acquisitions.list", response_model_exclude_unset=True)
async def list_acquisitions(stations: ServedStations, query: Annotated[AcquisitionQuery, Query()]) -> AcquisitionPage:
    """Search local and replicated Station histories. Total counts matches before pagination.
    Reuse the opaque cursor with the same filters and order. Only the page size may change."""
    signature = hashlib.sha256(query.model_dump_json(exclude={"limit", "cursor"}).encode()).hexdigest()
    before = None
    as_of = now()
    if query.cursor:
        try:
            previous, as_of, before = _CURSOR.validate_json(base64.urlsafe_b64decode(query.cursor))
        except ValueError:
            raise RejectedError("Invalid acquisition cursor.") from None
        if not 0 <= as_of < 2**63 or (isinstance(before[0], int) and not -(2**63) <= before[0] < 2**63):
            raise RejectedError("Invalid acquisition cursor.")
        if previous != signature:
            raise RejectedError("The acquisition query changed. Start with the first page.")
    registered = await stations.listed()
    rows: list[dict[str, Any]] = []
    total = 0
    try:
        for station_id in dict.fromkeys(query.station or registered):
            if station_id not in registered:
                raise NotFoundError(f"No Station {station_id}.")
            page = await registered[station_id].history.acquisitions(query, before, as_of)
            rows.extend({**row, "station_id": station_id} for row in page.rows)
            total += page.total
    except (OSError, sqlite3.Error) as error:
        raise RejectedError("Cannot read Station history.") from error

    def key(row: dict[str, Any]) -> Cursor:
        return row["sort_key"], row["id"]

    rows.sort(key=key, reverse=query.desc)
    cursor = None
    if len(rows) > query.limit:
        token = _CURSOR.dump_json((signature, as_of, key(rows[query.limit - 1])))
        cursor = base64.urlsafe_b64encode(token).decode()
    items = [AcquisitionSummary.model_validate(row) for row in rows[: query.limit]]
    return AcquisitionPage(items=items, next_cursor=cursor, total=total)


def _acquisition_response(station_id: str, row: dict[str, Any], tag: str) -> Response:
    acquisition = Acquisition.model_validate_json(row["acquisition_json"])
    detail = AcquisitionDetail(
        station_id=station_id,
        acquisition=acquisition,
        report=acquisition.report(),
        tasks=acquisition.tasks(),
        instrument_name=row["instrument_name"],
    )
    return Response(detail.model_dump_json(by_alias=True), media_type="application/json", headers={"ETag": tag})


@router.get("/acquisitions/{acquisition_id}", response_model=AcquisitionDetail, operation_id="acquisitions.get")
async def recorded_acquisition(acquisition_id: str, request: Request, station: AcquisitionOwner) -> Response:
    return await history_response(request, station, station.history.acquisition(acquisition_id))


@router.get("/acquisitions/{acquisition_id}/log", operation_id="acquisitions.log", response_model=LogPage)
async def recorded_log(
    acquisition_id: str,
    request: Request,
    station: AcquisitionOwner,
    after_seq: AfterSeq = 0,
    limit: LogLimit = MAX_LOG_LINES,
) -> Response:
    return await history_response(request, station, station.history.log_page(after_seq, limit, acquisition_id))


# Detail also reads the owning Station database, which only the outer server can resolve.
@router.get("/procedures/{procedure_id}", operation_id="procedures.get")
async def procedure(procedure_id: str, stations: ServedStations) -> Procedure:
    """Load acquisition-backed metadata from its Station history."""
    row = await stations.hub.read(stations.hub.procedures.get, procedure_id)
    if row is None:
        raise NotFoundError("Unknown procedure.")
    if link := row.acquisition:
        station = await acquisition_owner(link.acquisition_id, stations)
        metadata = await station.history.task_metadata(link.acquisition_id, link.task_id)
        return row.model_copy(update={"metadata": metadata})
    return row


# === Stations ===


class StationList(BaseModel):
    items: list[ListedStation]


@router.get("/stations", operation_id="stations.list")
async def list_stations(stations: ServedStations) -> StationList:
    clients = await stations.listed()
    return StationList(items=[await client.summary() for client in clients.values()])


@router.get("/stations/{station_id}", operation_id="stations.get")
async def station_detail(station: Annotated[StationClient, Depends(get_station)]) -> ListedStation:
    return await station.summary()


@router.get("/stations/{station_id}/logs", operation_id="stations.logs", response_model=LogPage)
async def logs(
    station: Annotated[StationClient, Depends(get_station)],
    request: Request,
    after_seq: AfterSeq = 0,
    limit: LogLimit = MAX_LOG_LINES,
) -> Response:
    return await history_response(request, station, station.history.log_page(after_seq, limit))


@router.api_route(
    "/stations/{station_id}/data/{path:path}", methods=["GET", "HEAD"], response_model=None, include_in_schema=False
)
async def data(station: Annotated[StationClient, Depends(get_station)], path: str, request: Request) -> Response:
    if station.files is None:
        raise NotFoundError("This server has no image files of the station.")
    return await station.files.get_response(path, request.scope)


# Keep the catch-all after every route served locally.
METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
"""Every method that a window may use for an operation."""


@router.api_route("/stations/{station_id}/{path:path}", methods=METHODS, response_model=None, include_in_schema=False)
async def pass_on(station: Annotated[StationClient, Depends(get_station)], request: Request) -> Response:
    operation = await OperationRequest.from_request(request)
    try:
        answer = await station.request(operation)
    except OSError as error:
        code = UplinkIssueCode.STATION_OFFLINE
        return ProblemDetails.unreachable(code, "The station does not answer.", request.url.path, error).response()
    return answer.response()


def feed_sockets(stations: Stations, transport: Transport) -> list[BaseRoute]:
    """Socket transports can run outside FastAPI, so they receive the Station directory directly."""

    async def admits(caller: Caller) -> bool:
        return await stations.find(caller.path_params["station_id"]) is not None

    async def state(connection: Connection) -> None:
        if (station := await stations.find(connection.caller.path_params["station_id"])) is not None:
            await station.feeds.state.write_to(connection)

    async def frames(connection: Connection) -> None:
        if (station := await stations.find(connection.caller.path_params["station_id"])) is not None:
            await station.feeds.frames.write_to(connection)

    return [
        *transport.serve(f"{STATION_PREFIX}/feed/state", state, admit=admits),
        *transport.serve(f"{STATION_PREFIX}/feed/frames", frames, admit=admits),
    ]
