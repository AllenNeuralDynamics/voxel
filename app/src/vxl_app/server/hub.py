"""Hub HTTP endpoints. Local reads use the Hub database or its replica. Changes go to the owning Hub.
Procedure detail also needs Station history and runs on the outer server.
"""

from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Body, Depends, FastAPI, Query
from fastapi.routing import APIRoute
from pydantic import BaseModel, TypeAdapter
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from vxlib.domain.metadata import AppliesTo, MetadataSchema, MetadataSchemaRef
from vxlib.domain.storage import FolderLayout, ImageLocation
from vxlib.issues import NotFoundError, RejectedError

from vxl_app.api.operations import (
    STATION_ID_HEADER,
    By,
    OperationJournal,
    OperationRequest,
    OperationResponse,
)
from vxl_app.api.problems import PROBLEM_RESPONSES, ProblemDetails, answer_failures
from vxl_app.hub.acquisitions import Location
from vxl_app.hub.db import HubDatabase, HubReader, HubReplica
from vxl_app.hub.export import SECTIONS, HubExport, ImportedItem, Section, apply_import, preview_import, read_export
from vxl_app.hub.folder_layouts import NewFolderLayout
from vxl_app.hub.metadata_types import MetadataType
from vxl_app.hub.people import NewPerson, Person, PersonChange
from vxl_app.hub.procedures import NewProcedure, Procedure, ProcedureChange
from vxl_app.hub.samples import NewSample, Sample, SampleChange, SampleDetail, SamplePage, SampleQuery
from vxl_app.hub.stores import Store
from vxl_app.settings import HUB_PREFIX, UplinkIssueCode

if TYPE_CHECKING:
    from starlette.types import ASGIApp


PREVIEW = ":previewImport"
"""The end of the path of a request that shows what a change would do, and changes nothing."""


_SECTIONS: TypeAdapter[list[Section]] = TypeAdapter(list[Section])


type ToHub = Callable[[OperationRequest], Awaitable[OperationResponse]]
"""How a station sends 1 operation to its hub."""


def _reader(request: Request) -> HubReader:
    return request.app.state.hub


def _records(request: Request) -> HubDatabase:
    return request.app.state.hub


def _to_hub(request: Request) -> ToHub:
    return request.app.state.to_hub


type Reader = Annotated[HubReader, Depends(_reader)]
type Records = Annotated[HubDatabase, Depends(_records)]


reads = APIRouter(responses=PROBLEM_RESPONSES, redirect_slashes=False)
"""The routes that read the hub's records, or a station's replica of them, which answer the same on both."""

changes = APIRouter(responses=PROBLEM_RESPONSES, redirect_slashes=False)
"""The routes that change the hub's records: only on the hub's own server. Each change is a row of the hub's journal,
with the person in ``Vxl-Operator``; a request with an ``Idempotency-Key`` runs 1 time."""


@reads.get("/folder-layouts", operation_id="folder_layouts.list")
async def layouts(hub: Reader) -> list[FolderLayout]:
    return await hub.read(hub.folder_layouts.listed)


@reads.get("/stores", operation_id="stores.list")
async def stores(hub: Reader) -> list[Store]:
    return list((await hub.read(hub.stores.listed)).values())


@reads.get("/setup", response_model=HubExport, operation_id="setup.export")
async def export(hub: Reader, only: str | None = None) -> Response:
    """The setup file: every section, or the sections in ``only``, such as ``people,stores``."""
    sections = SECTIONS if only is None else _SECTIONS.validate_python(only.split(","))
    found = await hub.read(read_export, hub, sections)
    return JSONResponse(found.model_dump(mode="json", include={"schema_version", *sections}))


@reads.get("/procedure-types/{station_id}", operation_id="procedure_types.list")
async def offered(hub: Reader, station_id: str) -> list[MetadataType]:
    return await hub.read(hub.metadata_types.offered, station_id)


@reads.get("/metadata-schemas", operation_id="metadata_schemas.list")
async def types(hub: Reader, applies_to: AppliesTo = "procedure") -> list[MetadataType]:
    return await hub.read(hub.metadata_types.types, applies_to)


@reads.get("/metadata-schemas/{type_id}/{version}", operation_id="metadata_schemas.get")
async def schema(hub: Reader, type_id: str, version: int) -> dict[str, Any]:
    ref = MetadataSchemaRef(type_id=type_id, version=version)
    if (found := await hub.read(hub.metadata_types.schema, ref)) is None:
        raise NotFoundError(f"No metadata type {ref.type_id} version {ref.version}.")
    return found.body


@reads.get("/people", operation_id="people.list")
async def people(hub: Reader) -> list[Person]:
    return await hub.read(hub.people.listed)


@reads.get("/samples", operation_id="samples.list")
async def samples(hub: Reader, q: str = "", limit: Annotated[int | None, Query(ge=1, le=1000)] = None) -> list[Sample]:
    return await hub.read(hub.samples.listed, q, limit)


@reads.get("/samples/names", operation_id="samples.names")
async def sample_names(hub: Reader, ids: Annotated[list[str], Query(alias="id")]) -> dict[str, str]:
    """Current labels for sample references, including archived samples."""
    return await hub.read(hub.samples.names, ids)


@reads.get("/samples/search", operation_id="samples.search")
async def search_samples(hub: Reader, query: Annotated[SampleQuery, Query()]) -> SamplePage:
    """Page active samples. Each started imaging task counts as a procedure, each distinct acquisition as one run.
    The last procedure is the most recently started. Keep filters and sort order unchanged when using a cursor."""
    return await hub.read(hub.samples.search, query)


@reads.get("/samples/{row_id}", operation_id="samples.get")
async def sample(hub: Reader, row_id: str) -> SampleDetail:
    """Read one sample and its direct physical parents and children, including archived records."""
    return await hub.read(hub.samples.detail, row_id)


@changes.put("/samples/{sample_id}/parents/{parent_id}", operation_id="samples.add_parent")
async def add_parent(hub: Records, by: By, sample_id: str, parent_id: str) -> Sample:
    return await hub.write(hub.samples.link, sample_id, parent_id, by)


@reads.get("/acquisitions/{acquisition_id}/locations", operation_id="acquisitions.locations")
async def locations(hub: Reader, acquisition_id: str, history: bool = False) -> list[Location]:
    return await hub.read(hub.acquisitions.locations, acquisition_id, history)


@changes.post("/acquisitions/{acquisition_id}/locations", operation_id="acquisitions.register_location")
async def register_location(hub: Records, by: By, acquisition_id: str, address: ImageLocation) -> Location:
    return await hub.write(hub.acquisitions.register, acquisition_id, address, by)


@changes.delete(
    "/acquisitions/{acquisition_id}/locations/{location_id}",
    status_code=204,
    operation_id="acquisitions.retire_location",
)
async def retire_location(hub: Records, by: By, acquisition_id: str, location_id: str) -> None:
    await hub.write(hub.acquisitions.retire, acquisition_id, location_id, by)


@reads.get("/procedures", operation_id="procedures.list")
async def procedures(hub: Reader, sample: str | None = None) -> list[Procedure]:
    return await hub.read(hub.procedures.listed, sample)


@changes.delete("/stations/{station_id}", status_code=HTTPStatus.NO_CONTENT, operation_id="stations.remove")
async def remove_station(hub: Records, station_id: str) -> None:
    """Take the station ``station_id`` out of the hub, and drop a join code for its name."""
    if not await hub.write(hub.stations.remove, station_id):
        raise NotFoundError(f"No station {station_id}.")


class Invitation(BaseModel):
    name: str
    expires_at: int


@changes.get("/join-codes", operation_id="join_codes.list")
async def join_codes(hub: Records) -> dict[str, list[Invitation]]:
    """Each name with a join code that still works, and when it stops working."""
    invited = await hub.read(hub.stations.invited)
    return {"items": [Invitation(name=name, expires_at=at) for name, at in invited]}


@changes.post("/join-codes", status_code=HTTPStatus.CREATED, operation_id="join_codes.create")
async def invite(hub: Records, name: Annotated[str, Body(embed=True, min_length=1)]) -> dict[str, str]:
    try:
        code = await hub.write(hub.stations.invite, name)
    except ValueError as error:  # its text says why
        raise RejectedError(str(error)) from None
    return {"code": code}


@changes.post("/folder-layouts", status_code=HTTPStatus.CREATED, operation_id="folder_layouts.create")
async def add_layout(hub: Records, by: By, layout: NewFolderLayout) -> FolderLayout:
    return await hub.write(hub.folder_layouts.add, layout, by)


@changes.post("/stores", operation_id="stores.set")
async def set_store(hub: Records, by: By, store: Store) -> Store:
    return await hub.write(hub.stores.set, store, by)


@changes.post("/setup:import", operation_id="setup.import")
async def import_file(hub: Records, by: By, file: HubExport) -> list[ImportedItem]:
    return await hub.write(apply_import, hub, file, by)


@changes.post(f"/setup{PREVIEW}", operation_id="setup.preview")
async def preview(hub: Records, by: By, file: HubExport) -> list[ImportedItem]:
    return await hub.write(preview_import, hub, file, by)


@changes.post("/procedure-types/{station_id}", status_code=HTTPStatus.NO_CONTENT, operation_id="procedure_types.link")
async def link(hub: Records, by: By, station_id: str, type_id: Annotated[str, Body(embed=True, min_length=1)]) -> None:
    await hub.write(hub.metadata_types.link_station, station_id, type_id, by)


@changes.delete(
    "/procedure-types/{station_id}/{type_id}", status_code=HTTPStatus.NO_CONTENT, operation_id="procedure_types.unlink"
)
async def unlink(hub: Records, station_id: str, type_id: str) -> None:
    await hub.write(hub.metadata_types.unlink_station, station_id, type_id)


class ImportedSchema(BaseModel):
    type: MetadataType
    added: bool


@changes.post("/metadata-schemas", operation_id="metadata_schemas.import", responses={201: {"model": ImportedSchema}})
async def import_schema(hub: Records, by: By, body: dict[str, Any], response: Response) -> ImportedSchema:
    """Import a JSON schema. Return 201 when this adds a version."""
    try:
        schema = MetadataSchema(body)
    except ValueError as error:
        raise RejectedError("The schema is not a metadata schema.") from error
    found, added = await hub.write(hub.metadata_types.import_schema, schema, by)
    if added:
        response.status_code = HTTPStatus.CREATED
    return ImportedSchema(type=found, added=added)


@changes.post("/people", status_code=HTTPStatus.CREATED, operation_id="people.create")
async def add_person(hub: Records, by: By, person: NewPerson) -> Person:
    return await hub.write(hub.people.add, person, by)


@changes.patch("/people/{person_id}", operation_id="people.update")
async def change_person(hub: Records, person_id: str, change: PersonChange) -> Person:
    return await hub.write(hub.people.change, person_id, change)


@changes.post("/people/{person_id}:merge", operation_id="people.merge")
async def merge(hub: Records, by: By, person_id: str, into: Annotated[str, Body(embed=True)]) -> Person:
    return await hub.write(hub.people.merge, person_id, into, by)


@changes.post("/people/{person_id}:unmerge", operation_id="people.unmerge")
async def unmerge(hub: Records, person_id: str) -> Person:
    return await hub.write(hub.people.unmerge, person_id)


@changes.post("/samples", status_code=HTTPStatus.CREATED, operation_id="samples.create")
async def add_sample(hub: Records, by: By, sample: NewSample) -> Sample:
    return await hub.write(hub.samples.add, sample, by)


@changes.patch("/samples/{row_id}", operation_id="samples.update")
async def change_sample(
    hub: Records,
    by: By,
    row_id: str,
    change: Annotated[SampleChange, Body(media_type="application/merge-patch+json")],
) -> Sample:
    return await hub.write(hub.samples.change, row_id, change, by)


@changes.post("/samples/{row_id}:archive", operation_id="samples.archive")
async def archive_sample(hub: Records, by: By, row_id: str) -> Sample:
    return await hub.write(hub.samples.archive, row_id, by)


@changes.post("/procedures", status_code=HTTPStatus.CREATED, operation_id="procedures.create")
async def record_procedure(hub: Records, by: By, procedure: NewProcedure) -> Procedure:
    return await hub.write(hub.procedures.record, procedure, by)


@changes.patch("/procedures/{row_id}", operation_id="procedures.update")
async def change_procedure(
    hub: Records,
    by: By,
    row_id: str,
    change: Annotated[ProcedureChange, Body(media_type="application/merge-patch+json")],
) -> Procedure:
    return await hub.write(hub.procedures.change, row_id, change, by)


@changes.post("/procedures/{row_id}:archive", operation_id="procedures.archive")
async def archive_procedure(hub: Records, by: By, row_id: str) -> Procedure:
    return await hub.write(hub.procedures.archive, row_id, by)


async def pass_on(to_hub: Annotated[ToHub, Depends(_to_hub)], request: Request) -> Response:
    operation = await OperationRequest.from_request(request)
    try:
        answer = await to_hub(operation)
    except OSError as error:  # TimeoutError and ConnectionError are OSErrors
        code = UplinkIssueCode.HUB_OFFLINE
        return ProblemDetails.unreachable(code, "The hub does not answer.", request.url.path, error).response()
    return answer.response()


remote = APIRouter(responses=PROBLEM_RESPONSES, redirect_slashes=False)
"""Each route of :data:`changes`, passed on to a hub on another computer through the station's uplink. While the hub
does not answer, the answer is a ``502`` problem with the code ``uplink.hub_offline``. Any other path is a ``404`` of
this server, also while the hub is offline."""
for _route in changes.routes:
    if isinstance(_route, APIRoute) and _route.methods:
        remote.add_api_route(_route.path, pass_on, methods=list(_route.methods), include_in_schema=False)


def _app(hub: HubReader, *routers: APIRouter) -> FastAPI:
    app = FastAPI(title="Voxel hub", responses=PROBLEM_RESPONSES, redirect_slashes=False)
    app.state.hub = hub
    for router in routers:
        app.include_router(router)
    answer_failures(app)
    return app


def create_hub_app(hub: HubDatabase) -> "ASGIApp":
    """The hub of this computer, the app to mount at :data:`HUB_PREFIX`: the reads and the changes of ``hub``, with
    each change in its operations. A row's path is under ``/api``, such as ``/people``. A preview changes
    nothing, so it gets no row."""
    app = _app(hub, reads, changes)
    return OperationJournal(hub).wrap(
        app, prefix="/api", recorded=lambda path: not path.endswith(PREVIEW), retry_creates=("/samples", "/people")
    )


def create_remote_hub_app(replica: HubReplica, to_hub: ToHub) -> "ASGIApp":
    """The hub's routes on the server of a station whose hub runs on another computer, the app to mount at
    :data:`HUB_PREFIX`, as on the hub's server. The reads answer from ``replica``, a station's replica of the hub's
    records, also while the hub is offline. Each change goes to the hub through ``to_hub``."""
    app = _app(replica, reads, remote)
    app.state.to_hub = to_hub
    return app


async def answer_hub(app: "ASGIApp", operation: OperationRequest, station_id: str) -> OperationResponse:
    """Answer 1 operation that the station ``station_id`` asked of the hub of this computer: of its windows, through
    its uplink, or of its outbox. ``app`` is :func:`create_hub_app`. The journal names the station."""
    if operation.target.startswith(f"{HUB_PREFIX}/"):
        headers = {**operation.headers, STATION_ID_HEADER.lower(): station_id}
        return await operation.model_copy(update={"headers": headers}).answer(app, HUB_PREFIX)
    missing = ProblemDetails.of(NotFoundError(f"No hub route {operation.target}."), operation.target)
    body = missing.model_dump_json(exclude_none=True)
    return OperationResponse(status=missing.status, headers={"content-type": "application/problem+json"}, body=body)


__all__ = [
    "PREVIEW",
    "ToHub",
    "answer_hub",
    "changes",
    "create_hub_app",
    "create_remote_hub_app",
    "reads",
    "remote",
]
