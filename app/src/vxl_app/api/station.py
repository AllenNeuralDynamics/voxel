"""Fixed Station routes shared by the service and the server's OpenAPI schema.

The service binds these handlers to its Station. The server proxies requests and can describe
the same handlers without importing the instrument runtime.
"""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from enum import StrEnum
from http import HTTPStatus
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, Response
from pydantic import Field
from vxlib.domain.inspection import InstalledInstrument, InstrumentInspection
from vxlib.schema import FrozenModel

from vxl_app.api.instrument import InstrumentOperations
from vxl_app.api.instrument import router as instrument_routes
from vxl_app.api.problems import PROBLEM_RESPONSES


class StationStatus(StrEnum):
    """Lifecycle status of the station's active session."""

    IDLE = "idle"
    OPENING = "opening"
    ACTIVE = "active"
    CLOSING = "closing"
    FAULTED = "faulted"
    CLOSED = "closed"


class SessionInfo(FrozenModel):
    """Stable identity of one opened instrument session."""

    id: UUID
    instrument_name: str = Field(min_length=1)


class _Folder(Protocol):
    def inspection(self) -> InstrumentInspection: ...


class _Session(Protocol):
    @property
    def info(self) -> SessionInfo: ...
    def lend(self) -> AbstractAsyncContextManager[InstrumentOperations]: ...


class StationOperations(Protocol):
    """The Station operations shared by all instrument kinds."""

    def discover_instruments(self) -> dict[str, InstalledInstrument]: ...
    def inspect(self, name: str) -> _Folder: ...
    async def open_session(self, instrument_name: str) -> SessionInfo: ...
    def require_session(self, session_id: UUID) -> _Session: ...
    async def close_session(self, session_id: UUID) -> None: ...


def _station(request: Request) -> StationOperations:
    return request.app.state.station


type ServedStation = Annotated[StationOperations, Depends(_station)]


router = APIRouter(responses=PROBLEM_RESPONSES, redirect_slashes=False)
"""The station's own routes (``app.state.station``): its installed instruments, and its session's open and close."""


@router.get("/instruments", operation_id="instruments.list")
def instruments(station: ServedStation) -> dict[str, InstalledInstrument]:
    """Installed folders by name, with the ID and group from each rig."""
    return station.discover_instruments()


@router.get("/instruments/{name}", operation_id="instruments.get")
def inspect(station: ServedStation, name: str) -> InstrumentInspection:
    """Read one instrument's files and check them together without opening hardware."""
    return station.inspect(name).inspection()


@router.post("/sessions", status_code=HTTPStatus.CREATED, operation_id="sessions.create")
async def open_session(
    station: ServedStation, instrument: Annotated[str, Body(embed=True)], request: Request, response: Response
) -> SessionInfo:
    """Open an installed instrument. A Station admits one session at a time."""
    info = await station.open_session(instrument)
    response.headers["Location"] = f"{request.url.path}/{info.id}"
    return info


@router.get("/sessions/{session_id}", operation_id="sessions.get")
async def session(station: ServedStation, session_id: UUID) -> SessionInfo:
    return station.require_session(session_id).info


@router.delete("/sessions/{session_id}", status_code=HTTPStatus.NO_CONTENT, operation_id="sessions.close")
async def close_session(station: ServedStation, session_id: UUID) -> None:
    await station.close_session(session_id)


async def _borrow(station: ServedStation, session_id: UUID, request: Request) -> AsyncIterator[None]:
    async with station.require_session(session_id).lend() as instrument:
        request.state.instrument = instrument
        yield


router.include_router(
    instrument_routes, prefix="/sessions/{session_id}/instrument", dependencies=[Depends(_borrow, scope="function")]
)
