"""The lab in the server, and what the station of a computer uses of its lab.

- :class:`LabRoutes` is the lab of this computer: its routes under ``/api/lab``, for the lab's app and for
  ``vxl lab``, and what the server asks of it for the uplinks of other stations, as direct calls.
- :class:`LabGateway` is what the station of this computer uses of its lab, wherever the lab runs: the lab's lists
  under ``/api/stations/<id>``, with the changes that the station's :class:`LabOutbox` waits to send."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import sqlite3
import uuid
from collections.abc import Awaitable, Callable, Sequence
from http import HTTPStatus
from importlib import metadata
from typing import TYPE_CHECKING, Any, Self, get_args
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from vxl_core.acquisition import Acquisition, Operator
from vxl_core.errors import NotFoundError, RejectedError, RequestIssueCode
from vxl_core.files import Database, DatabaseSchema, read_only
from vxl_core.metadata import AppliesTo, MetadataSchema
from vxlib.issues import Problem
from vxlib.schema import FrozenModel, new_id

from vxl.lab import (
    ChangedTable,
    LabRecords,
    NewExperiment,
    NewFolderLayout,
    NewPerson,
    NewProcedure,
    NewProject,
    NewSpecimen,
    NewWorkflow,
    PersonChange,
    ProcedureAcquisition,
    ProcedureStatus,
    StationCopies,
    Store,
    TypedRowChange,
)
from vxl.lab.export import SECTIONS, LabExport, Section
from vxl.lab.metadata import MetadataSchemaRef
from vxl.operations import OperationJournal
from vxl.replication import now
from vxl.settings import LabSettings, VoxelSettings
from vxl.station.logs import unix_time_us
from vxl.web.feed import FeedCursor
from vxl.web.journal import find_operator, journaled, replay_body
from vxl.web.problems import ProblemDetails
from vxl.web.uplink import (
    PASSED_HEADERS,
    Accepted,
    AddPerson,
    AddSpecimen,
    Hello,
    JoinRequest,
    JoinResponse,
    LabChange,
    LabChangeApplied,
    LabChangeRefused,
    LabChangeRequest,
    OperationRequest,
    OperationResponse,
    RecordProcedure,
    Refused,
    TableCursors,
    UplinkIssueCode,
)

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

    from starlette.types import ASGIApp, Message

    from vxl.lab import LabRecordsReader


logger = logging.getLogger(__name__)


PREFIX = "/api/lab"
"""The path of the lab's routes on its server."""


_APPLIES_TO: TypeAdapter[AppliesTo] = TypeAdapter(AppliesTo)


_CHANGED: tuple[ChangedTable, ...] = get_args(ChangedTable.__value__)
"""The tables whose rows a ``PATCH`` changes and an ``:archive`` archives."""


type _Handler = Callable[[Request], Awaitable[Response]]


class LabRoutes:
    """The lab of this computer, in its server, from ``async with`` until its end. It changes ``lab``, the lab's
    records. :attr:`app` serves the lab's routes, mounted under :data:`PREFIX`, for the lab's app and for ``vxl lab``.
    Each change is a row of the lab's journal, with the person in ``Vxl-Operator``; a request with an
    ``Idempotency-Key`` runs 1 time. The server calls the rest directly, for the uplinks of other stations:
    :meth:`admits`, :meth:`answer_hello`, :meth:`join`, :meth:`apply_change`, :meth:`lab_cursors`, and
    :attr:`copies`, the lab's copies of the stations' records in ``stations``.

    The routes: ``GET /stations``, ``DELETE /stations/<name>``, ``POST /join-codes`` (``name``), ``GET``, ``POST``
    and ``DELETE /stations/<id>/procedure-types[/<type id>]``; ``GET`` and ``POST /metadata-schemas``
    (``?applies_to=``; the body of a ``*.schema.json`` file), ``GET /metadata-schemas/<type id>/<version>``; ``GET``
    and ``POST /people``, ``PATCH /people/<id>``, ``POST /people/<id>:merge`` (``into``) and ``:unmerge``; ``GET``
    and ``POST`` of ``/folder-layouts``, ``/projects``, ``/experiments`` (``?project=``), ``/specimens``
    (``?experiment=``), ``/procedures`` (``?specimen=``), ``/workflows`` and ``/stores``; ``POST
    /specimens/<id>/workflows`` (``workflow_id``); ``PATCH`` and ``POST :archive`` of 1 project, experiment, specimen
    or procedure.

    The station of this computer, when ``settings`` has one, is in the lab from the start: it uses ``lab`` itself,
    and it never uplinks."""

    def __init__(self, settings: VoxelSettings, *, lab: LabRecords, stations: Path) -> None:
        if not isinstance(settings.lab, LabSettings):
            raise ValueError("The file voxel.yaml has no lab section.")
        self._settings = settings
        self.lab = lab
        self.copies = StationCopies(stations, settings.id if settings.station is not None else None)
        self._journal = OperationJournal(lab.database)
        self._applying: set[str] = set()
        self.name = settings.lab.name
        lab_routes: list[tuple[str, str, _Handler]] = [
            ("GET", "/stations", self._stations),
            ("DELETE", "/stations/{name}", self._remove_station),
            ("GET", "/stations/{station_id}/procedure-types", self._offered),
            ("POST", "/stations/{station_id}/procedure-types", self._link),
            ("DELETE", "/stations/{station_id}/procedure-types/{type_id}", self._unlink),
            ("POST", "/join-codes", self._invite),
            ("GET", "/metadata-schemas", self._types),
            ("POST", "/metadata-schemas", self._import),
            ("GET", "/metadata-schemas/{type_id}/{version:int}", self._schema),
            ("GET", "/people", self._people),
            ("POST", "/people", self._add_person),
            ("PATCH", "/people/{person_id}", self._change_person),
            ("POST", "/people/{person_id}:merge", self._merge),
            ("POST", "/people/{person_id}:unmerge", self._unmerge),
            ("GET", "/folder-layouts", self._layouts),
            ("POST", "/folder-layouts", self._add_layout),
            ("GET", "/projects", self._projects),
            ("POST", "/projects", self._add_project),
            ("GET", "/experiments", self._experiments),
            ("POST", "/experiments", self._add_experiment),
            ("GET", "/specimens", self._specimens),
            ("POST", "/specimens", self._add_specimen),
            ("POST", "/specimens/{specimen_id}/workflows", self._assign_workflow),
            ("GET", "/procedures", self._procedures),
            ("POST", "/procedures", self._record_procedure),
            ("GET", "/workflows", self._workflows),
            ("POST", "/workflows", self._add_workflow),
            ("GET", "/stores", self._stores),
            ("POST", "/stores", self._set_store),
            ("GET", "/export", self._export),
            ("POST", "/import", self._import_file),
            ("POST", f"/import{PREVIEW}", self._preview_import),
            *(("PATCH", f"/{table}/{{row_id}}", self._change_row) for table in _CHANGED),
            *(("POST", f"/{table}/{{row_id}}:archive", self._archive_row) for table in _CHANGED),
        ]
        app = Starlette(routes=[Route(path, handler, methods=[method]) for method, path, handler in lab_routes])
        ProblemDetails.install(app)
        # A preview changes nothing, so it gets no row.
        self.app: ASGIApp = journaled(
            app, journal=self._journal, prefix=PREFIX, recorded=lambda path: not path.endswith(PREVIEW)
        )

    async def __aenter__(self) -> Self:
        await self._journal.interrupt_open()
        if (station := self._settings.station) is not None:
            await self.lab.add_local(self._settings.id, station.name)
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self._journal.flush()

    # === The uplinks of other stations ===

    def admits(self, station_id: str, token: str) -> bool:
        """Whether ``token`` is the token of the station ``station_id``, so that it may open an uplink socket."""
        return self.lab.stations.knows(station_id, token)

    def answer_hello(self, station_id: str, token: str, hello: Hello) -> Accepted | Refused:
        """The lab's answer to the ``hello`` of the station ``station_id`` with ``token``: it takes the uplink when the
        station runs the same Voxel and the lab knows the token."""
        if hello.version != (ours := metadata.version("vxl")):
            msg = f"The station runs Voxel {hello.version} and the lab runs {ours}: update one of them."
            return Refused(problem=_refusal(UplinkIssueCode.VERSION, msg, station_id))
        if not self.lab.stations.knows(station_id, token):
            msg = "The lab does not know this station: join it with a code from vxl lab invite."
            return Refused(problem=_refusal(UplinkIssueCode.UNKNOWN, msg, station_id))
        self.lab.stations.seen(station_id, hello.host, hello.version)
        return Accepted(lab_name=self.name, records=self.lab_cursors())

    def lab_cursors(self) -> TableCursors:
        """Where each table of the lab's records that a station copies is now."""
        source = self.lab.database_id()
        return {table: FeedCursor(stream_id=source, seq=seq) for table, seq in self.lab.cursors().items()}

    async def join(self, request: Request) -> Response:
        """The server's ``POST /api/stations/<id>/uplink:join``: a :class:`JoinRequest`. Its answer is a
        :class:`JoinResponse`, or a ``403`` problem."""
        asked = await _read(request, JoinRequest)
        station_id = request.path_params["station_id"]
        if asked.version != (ours := metadata.version("vxl")):
            msg = f"The station runs Voxel {asked.version} and the lab runs {ours}: update one of them."
            return _refusal(UplinkIssueCode.VERSION, msg, station_id).response()
        token = await self.lab.join(asked.code, station_id, asked.host, asked.version)
        if token is None:
            msg = "The join code is wrong, used or older than 1 hour: run vxl lab invite again."
            return _refusal(UplinkIssueCode.JOIN_CODE, msg, station_id).response()
        return _answered(JoinResponse(lab_name=self.name, token=token))

    async def apply_change(self, request: LabChangeRequest, station_id: str) -> LabChangeApplied | LabChangeRefused:
        """Apply 1 change of the outbox of the station ``station_id`` 1 time, by its request id. It gets the same row
        of the lab's journal as the route that makes the same change, such as ``POST /people``. A change that came
        before gets its first answer again. Raises when the lab cannot apply it now, such as while the first still
        runs: the station sends it again later."""
        request_id = request.request_id
        if request_id in self._applying:
            raise RuntimeError(f"the change {request_id} runs now")
        self._applying.add(request_id)  # before the wait below, so a copy that comes meanwhile is refused
        try:
            if (kept := await asyncio.to_thread(self._journal.answer, request_id)) is not None:
                return _change_answer(request_id, *kept)
            path, body = _route_of(request.change)
            started = self._journal.start(request.operator, "POST", path, body, request_id, station_id)
            try:
                made = await self._make(request.change, request.operator.id)
            except RejectedError as error:
                problem = ProblemDetails.from_error(error, PREFIX + path)
                self._journal.end(started, problem.status, problem.model_dump(mode="json", exclude_none=True))
                return LabChangeRefused(request_id=request_id, problem=problem)
            except BaseException as error:
                failed = error if isinstance(error, Exception) else RuntimeError("The change was stopped.")
                problem = ProblemDetails.from_error(failed, PREFIX + path)
                self._journal.end(started, problem.status, problem.model_dump(mode="json", exclude_none=True))
                raise
            self._journal.end(started, HTTPStatus.CREATED, made)
            return LabChangeApplied(request_id=request_id)
        finally:
            self._applying.discard(request_id)

    async def _make(self, change: LabChange, by: str) -> JsonValue:
        made: BaseModel
        match change:
            case AddPerson(person=person):
                made = await self.lab.add_person(person, by)
            case AddSpecimen(specimen=specimen):
                made = await self.lab.add_specimen(specimen, by)
            case RecordProcedure(procedure=procedure):
                made = await self.lab.record_procedure(procedure, by)
        return made.model_dump(mode="json")

    # === Stations ===

    async def _stations(self, _: Request) -> Response:
        found = await asyncio.to_thread(self.lab.stations.listed)
        invited = await asyncio.to_thread(self.lab.stations.invited)
        items = [dataclasses.asdict(station) for station in found]
        return JSONResponse({"items": items, "invited": [{"name": name, "expires_at": at} for name, at in invited]})

    async def _remove_station(self, request: Request) -> Response:
        if not await asyncio.to_thread(self.lab.stations.remove, request.path_params["name"]):
            raise NotFoundError(f"No station {request.path_params['name']}.")
        return Response(status_code=HTTPStatus.NO_CONTENT)

    async def _invite(self, request: Request) -> Response:
        asked = await _read(request, _Named)
        try:
            code = await asyncio.to_thread(self.lab.stations.invite, asked.name)
        except ValueError as error:  # its text says why
            raise RejectedError(str(error)) from None
        return JSONResponse({"code": code}, status_code=HTTPStatus.CREATED)

    async def _offered(self, request: Request) -> Response:
        return _listed(await asyncio.to_thread(self.lab.metadata.offered, request.path_params["station_id"]))

    async def _link(self, request: Request) -> Response:
        asked = await _read(request, _TypeId)
        await self.lab.link_station(request.path_params["station_id"], asked.type_id, _by(request))
        return Response(status_code=HTTPStatus.NO_CONTENT)

    async def _unlink(self, request: Request) -> Response:
        await self.lab.unlink_station(request.path_params["station_id"], request.path_params["type_id"])
        return Response(status_code=HTTPStatus.NO_CONTENT)

    # === Metadata types ===

    async def _types(self, request: Request) -> Response:
        applies_to = _APPLIES_TO.validate_python(request.query_params.get("applies_to", "procedure"))
        return _listed(await asyncio.to_thread(self.lab.metadata.types, applies_to))

    async def _import(self, request: Request) -> Response:
        try:
            schema = MetadataSchema.read(await request.body())
        except ValueError as error:
            raise RejectedError("The schema is not a metadata schema.") from error
        found, added = await self.lab.import_schema(schema, _by(request))
        status = HTTPStatus.CREATED if added else HTTPStatus.OK
        return JSONResponse({"type": found.model_dump(mode="json"), "added": added}, status_code=status)

    async def _schema(self, request: Request) -> Response:
        ref = MetadataSchemaRef(type_id=request.path_params["type_id"], version=request.path_params["version"])
        if (found := await asyncio.to_thread(self.lab.metadata.schema, ref)) is None:
            raise NotFoundError(f"No metadata type {ref.type_id} version {ref.version}.")
        return JSONResponse(found.body)

    # === People ===

    async def _people(self, _: Request) -> Response:
        return _listed(await asyncio.to_thread(self.lab.people.listed))

    async def _add_person(self, request: Request) -> Response:
        return _answered(await self.lab.add_person(await _read(request, NewPerson), _by(request)), HTTPStatus.CREATED)

    async def _change_person(self, request: Request) -> Response:
        change = await _read(request, PersonChange)
        return _answered(await self.lab.change_person(request.path_params["person_id"], change))

    async def _merge(self, request: Request) -> Response:
        asked = await _read(request, _Merge)
        return _answered(await self.lab.merge_person(request.path_params["person_id"], asked.into, _by(request)))

    async def _unmerge(self, request: Request) -> Response:
        return _answered(await self.lab.unmerge_person(request.path_params["person_id"]))

    # === Projects, experiments, specimens ===

    async def _layouts(self, _: Request) -> Response:
        return _listed(await asyncio.to_thread(self.lab.folder_layouts.listed))

    async def _add_layout(self, request: Request) -> Response:
        layout = await _read(request, NewFolderLayout)
        return _answered(await self.lab.add_folder_layout(layout, _by(request)), HTTPStatus.CREATED)

    async def _projects(self, _: Request) -> Response:
        return _listed(await asyncio.to_thread(self.lab.projects.listed))

    async def _add_project(self, request: Request) -> Response:
        project = await _read(request, NewProject)
        return _answered(await self.lab.add_project(project, _by(request)), HTTPStatus.CREATED)

    async def _experiments(self, request: Request) -> Response:
        found = await asyncio.to_thread(self.lab.experiments.listed)
        project = request.query_params.get("project")
        return _listed([each for each in found if project is None or each.project_id == project])

    async def _add_experiment(self, request: Request) -> Response:
        experiment = await _read(request, NewExperiment)
        return _answered(await self.lab.add_experiment(experiment, _by(request)), HTTPStatus.CREATED)

    async def _specimens(self, request: Request) -> Response:
        experiment = request.query_params.get("experiment")
        if experiment is None:
            raise RejectedError(_GIVE_EXPERIMENT, loc=("experiment",))
        return _listed(await asyncio.to_thread(self.lab.specimens.of_experiment, experiment))

    async def _add_specimen(self, request: Request) -> Response:
        specimen = await _read(request, NewSpecimen)
        return _answered(await self.lab.add_specimen(specimen, _by(request)), HTTPStatus.CREATED)

    async def _assign_workflow(self, request: Request) -> Response:
        asked = await _read(request, _WorkflowId)
        await self.lab.assign_workflow(request.path_params["specimen_id"], asked.workflow_id, _by(request))
        return Response(status_code=HTTPStatus.NO_CONTENT)

    async def _change_row(self, request: Request) -> Response:
        table = _table(request)
        change = await _read(request, TypedRowChange)
        return JSONResponse(await self.lab.change_row(table, request.path_params["row_id"], change, _by(request)))

    async def _archive_row(self, request: Request) -> Response:
        table = _table(request)
        return JSONResponse(await self.lab.archive_row(table, request.path_params["row_id"], _by(request)))

    # === Procedures, workflows, stores ===

    async def _procedures(self, request: Request) -> Response:
        specimen = request.query_params.get("specimen")
        if specimen is None:
            raise RejectedError("Give ?specimen= with the id of a specimen.", loc=("specimen",))
        return _listed(await asyncio.to_thread(self.lab.procedures.of_specimen, specimen))

    async def _record_procedure(self, request: Request) -> Response:
        procedure = await _read(request, NewProcedure)
        return _answered(await self.lab.record_procedure(procedure, _by(request)), HTTPStatus.CREATED)

    async def _workflows(self, _: Request) -> Response:
        return _listed(await asyncio.to_thread(self.lab.workflows.listed))

    async def _add_workflow(self, request: Request) -> Response:
        workflow = await _read(request, NewWorkflow)
        return _answered(await self.lab.add_workflow(workflow, _by(request)), HTTPStatus.CREATED)

    async def _stores(self, _: Request) -> Response:
        return _listed(list((await asyncio.to_thread(self.lab.stores.listed)).values()))

    async def _set_store(self, request: Request) -> Response:
        return _answered(await self.lab.set_store(await _read(request, Store), _by(request)))

    # === The lab file ===

    async def _export(self, request: Request) -> Response:
        only = request.query_params.get("only")
        sections = SECTIONS if only is None else _SECTIONS.validate_python(only.split(","))
        found = await asyncio.to_thread(self.lab.export, sections)
        return JSONResponse(found.model_dump(mode="json", include={"schema_version", *sections}))

    async def _import_file(self, request: Request) -> Response:
        return _listed(await self.lab.import_file(await _read(request, LabExport), _by(request)))

    async def _preview_import(self, request: Request) -> Response:
        return _listed(await self.lab.preview_import(await _read(request, LabExport), _by(request)))


PREVIEW = ":preview"
"""The end of the path of a request that shows what a change would do, and changes nothing."""

_SECTIONS: TypeAdapter[list[Section]] = TypeAdapter(list[Section])


async def _read[M: BaseModel](request: Request, model: type[M]) -> M:
    """The body of ``request`` as a ``model``. A body that does not fit raises the ``ValidationError``, which answers
    ``422`` with a problem for each value."""
    return model.model_validate_json(await request.body())


_GIVE_EXPERIMENT = "Give ?experiment= with the id of an experiment."


def _by(request: Request) -> str:
    """The id of who asked for ``request``."""
    return request.state.operator.id


def _table(request: Request) -> ChangedTable:
    """The table that the path of ``request`` names first."""
    return next(table for table in _CHANGED if request.url.path.startswith(f"{PREFIX}/{table}/"))


def _answered(model: BaseModel, status: int = HTTPStatus.OK) -> Response:
    return Response(model.model_dump_json(), status_code=status, media_type="application/json")


def _listed(models: list[Any]) -> Response:
    return Response(json.dumps([model.model_dump(mode="json") for model in models]), media_type="application/json")


class _Named(FrozenModel):
    name: str = Field(min_length=1)


class _TypeId(FrozenModel):
    type_id: str = Field(min_length=1)


class _WorkflowId(FrozenModel):
    workflow_id: str = Field(min_length=1)


class _Merge(FrozenModel):
    into: str


def _refusal(code: UplinkIssueCode, msg: str, station_id: str) -> ProblemDetails:
    """The ``403`` answer of a station that the lab does not take."""
    issue = Problem(code=code, msg=msg)
    return ProblemDetails.from_issues(HTTPStatus.FORBIDDEN, [issue], f"/api/stations/{station_id}")


def _route_of(change: LabChange) -> tuple[str, JsonValue]:
    """The path of the lab's route that makes ``change``, and the body that it takes: what the lab's journal keeps of
    the change."""
    match change:
        case AddPerson(person=person):
            return "/people", person.model_dump(mode="json")
        case AddSpecimen(specimen=specimen):
            return "/specimens", specimen.model_dump(mode="json")
        case RecordProcedure(procedure=procedure):
            return "/procedures", procedure.model_dump(mode="json")


def _change_answer(request_id: str, status: int, result: str | None) -> LabChangeApplied | LabChangeRefused:
    """The answer to a change whose end the lab's journal has already."""
    if status < HTTPStatus.BAD_REQUEST:
        return LabChangeApplied(request_id=request_id)
    try:
        problem = ProblemDetails.model_validate_json(result or "")
    except ValidationError:  # an answer too long to keep
        code = RequestIssueCode.FAILED if status >= HTTPStatus.INTERNAL_SERVER_ERROR else RequestIssueCode.REJECTED
        issue = Problem(code=code, msg="The lab did not apply the change.")
        problem = ProblemDetails.from_issues(status, [issue], PREFIX)
    return LabChangeRefused(request_id=request_id, problem=problem)


LAB_OUTBOX = "lab-outbox.sqlite3"
"""The file of the outbox of a station, in its folder under ``stations``."""


_GATEWAY_PATHS = frozenset({"metadata-schemas", "experiments", "specimens", "people", "stores"})
"""The first part of each path under ``/api/stations/<id>`` that the gateway serves."""


_ENDED_ACQUISITIONS = (
    "SELECT acquisition_json, change_seq FROM acquisitions WHERE change_seq > ? "
    "AND status IN ('completed', 'failed', 'cancelled', 'interrupted') ORDER BY change_seq"
)


class LabGateway:
    """What the station ``station_id`` of this computer uses of its lab, in its server, from ``async with`` until its
    end. ``lab`` is the lab's records: the lab's own when this computer runs the lab, else this computer's copy of
    them. ``outbox`` is the file of the station's :class:`LabOutbox`, and ``records`` the station's records, which the
    gateway only reads.

    :attr:`app` serves under ``/api/stations/<id>``: the procedure types that the station offers (``GET
    /metadata-schemas``), 1 of their schemas (``GET /metadata-schemas/<type id>/<version>``), the experiments, each
    with the folder layout of its project (``GET /experiments``), the specimens of 1 experiment with the next step of
    each (``GET /specimens?experiment=``), the people (``GET /people``) and the stores (``GET /stores``). Each list is
    the lab's, with the rows that the outbox adds, marked ``pending``. ``POST /people`` (a
    :class:`~vxl.lab.NewPerson`) and ``POST /specimens`` (a :class:`~vxl.lab.NewSpecimen`) add a change to the
    outbox: ``202``.

    It reads each acquisition that ended in ``records``, every ``poll_s``, and adds the procedures that it records to
    the outbox (:func:`procedure_requests`). :meth:`send_outbox` sends the outbox to the lab."""

    def __init__(
        self, station_id: str, *, lab: LabRecordsReader, outbox: Path, records: Path, poll_s: float = 1.0
    ) -> None:
        self.station_id = station_id
        self.lab = lab
        self.outbox = LabOutbox(outbox)
        self._records = records
        self._poll_s = poll_s
        self._prefix = f"/api/stations/{station_id}"
        self._added = asyncio.Event()
        self._queueing: asyncio.Task[None] | None = None
        prefix = self._prefix
        self.app = Starlette(
            routes=[
                Route(f"{prefix}/metadata-schemas", self._metadata_schemas, methods=["GET"]),
                Route(f"{prefix}/metadata-schemas/{{type_id}}/{{version:int}}", self._metadata_schema, methods=["GET"]),
                Route(f"{prefix}/experiments", self._experiments, methods=["GET"]),
                Route(f"{prefix}/specimens", self._specimens, methods=["GET"]),
                Route(f"{prefix}/specimens", self._add_specimen, methods=["POST"]),
                Route(f"{prefix}/people", self._people, methods=["GET"]),
                Route(f"{prefix}/people", self._add_person, methods=["POST"]),
                Route(f"{prefix}/stores", self._stores, methods=["GET"]),
            ]
        )
        ProblemDetails.install(self.app)

    async def __aenter__(self) -> Self:
        self._queueing = asyncio.create_task(self._queue_procedures())
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        if self._queueing is not None:
            self._queueing.cancel()
            await asyncio.gather(self._queueing, return_exceptions=True)

    def serves(self, target: str) -> bool:
        """Whether the operation at ``target``, a path with its query, is for the gateway."""
        path = unquote(urlsplit(target).path)
        if not path.startswith(f"{self._prefix}/"):
            return False
        return path.removeprefix(f"{self._prefix}/").split("/", 1)[0] in _GATEWAY_PATHS

    async def request(self, operation: OperationRequest) -> OperationResponse:
        """Answer 1 operation of a window with :attr:`app`, in this process."""
        path, _, query = operation.target.partition("?")
        body = operation.body.encode()
        headers = [
            (name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in operation.headers.items()
        ]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": operation.method,
            "scheme": "http",
            "path": unquote(path),
            "raw_path": path.encode("latin-1"),
            "query_string": query.encode("latin-1"),
            "root_path": "",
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

        await self.app(scope, replay_body(body), send)
        passed = {name: value for name, value in answer_headers.items() if name in PASSED_HEADERS}
        text = b"".join(chunks).decode(errors="replace")
        return OperationResponse(request_id=operation.request_id, status=status, headers=passed, body=text)

    async def send_outbox(
        self, to_lab: Callable[[LabChangeRequest], Awaitable[LabChangeApplied | LabChangeRefused]]
    ) -> None:
        """Send each waiting change of the outbox to the lab with ``to_lab``, oldest first, and keep each answer. Then
        wait for a new change, or ``poll_s``, and look again. When ``to_lab`` raises, such as when the lab gives no
        answer, the round stops: the change goes again in the next round, and the lab applies it 1 time by its request
        id. Runs until cancelled."""
        failing = False
        while True:
            self._added.clear()
            try:
                for asked in await asyncio.to_thread(self.outbox.waiting):
                    answer = await to_lab(asked)
                    await asyncio.to_thread(self.outbox.answer, answer)
                    if isinstance(answer, LabChangeRefused):
                        detail = answer.problem.detail
                        logger.warning(
                            "The lab refused %s of station %s: %s", asked.request_id, self.station_id, detail
                        )
            except Exception as error:  # anything: the loop must outlive it, and the next round sends again
                if not failing:
                    logger.warning("The outbox of station %s does not reach the lab: %r", self.station_id, error)
                failing = True
            else:
                if failing:
                    logger.info("The outbox of station %s reaches the lab again", self.station_id)
                failing = False
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._added.wait(), self._poll_s)

    async def _queue_procedures(self) -> None:
        """Add the procedures of each acquisition that ended to the outbox: from the first acquisition, then every
        ``poll_s``."""
        after = 0
        failing = False
        while True:
            try:
                after, added = await asyncio.to_thread(self._queue_ended, after)
            except (OSError, ValueError, sqlite3.Error) as error:
                if not failing:
                    logger.warning("Cannot read the acquisitions of station %s: %r", self.station_id, error)
                failing = True
            else:
                failing = False
                if added:
                    self._added.set()
            await asyncio.sleep(self._poll_s)

    def _queue_ended(self, after: int) -> tuple[int, int]:
        """Add the procedures of each acquisition that ended after the change ``after`` of the station's records.
        Give back the last change read, and how many procedures were added. An acquisition read again adds nothing:
        the request id of each procedure comes from its acquisition and its task. An acquisition that ends later gets
        a later change."""
        if not self._records.exists():
            return after, 0
        connection = read_only(self._records)
        try:
            rows = connection.execute(_ENDED_ACQUISITIONS, (after,)).fetchall()
        finally:
            connection.close()
        if not rows:
            return after, 0
        asked = [
            request
            for row in rows
            for request in procedure_requests(Acquisition.from_readers(json.loads(row[0])), self.station_id)
        ]
        added = self.outbox.add(asked, self.lab.database_id()) if asked else 0
        return int(rows[-1][1]), added

    async def _ask(self, request: Request, change: LabChange) -> None:
        """Add ``change`` to the outbox, asked for by the operator of ``request``."""
        asked = LabChangeRequest(request_id=new_id(), operator=find_operator(request), change=change)
        await asyncio.to_thread(self.outbox.add, [asked], self.lab.database_id())
        self._added.set()

    async def _metadata_schemas(self, _: Request) -> Response:
        return _listed(await asyncio.to_thread(self.lab.metadata.offered, self.station_id))

    async def _metadata_schema(self, request: Request) -> Response:
        ref = MetadataSchemaRef(type_id=request.path_params["type_id"], version=request.path_params["version"])
        if (found := await asyncio.to_thread(self.lab.metadata.schema, ref)) is None:
            raise NotFoundError(f"The lab has no version {ref.version} of the metadata type {ref.type_id}.")
        return JSONResponse(found.body)

    async def _experiments(self, _: Request) -> Response:
        def read() -> list[dict[str, Any]]:
            layouts = self.lab.folder_layouts
            return [
                {**experiment.model_dump(mode="json"), "folder_layout": layout.model_dump(mode="json")}
                for experiment in self.lab.experiments.listed()
                if (layout := layouts.of_experiment(experiment.id)) is not None
            ]

        return JSONResponse(await asyncio.to_thread(read))

    async def _specimens(self, request: Request) -> Response:
        experiment = request.query_params.get("experiment")
        if experiment is None:
            raise RejectedError(_GIVE_EXPERIMENT, loc=("experiment",))

        def read(experiment: str) -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = [
                {**specimen.model_dump(mode="json"), "pending": False}
                for specimen in self.lab.specimens.of_experiment(experiment)
            ]
            known = {row["id"] for row in found}
            added = [each.change.specimen for each in self.outbox.waiting() if isinstance(each.change, AddSpecimen)]
            found += [
                {**specimen.model_dump(mode="json"), "pending": True}
                for specimen in added
                if specimen.experiment_id == experiment and specimen.id not in known
            ]
            steps = self.lab.workflows.next_steps([row["id"] for row in found])
            return [{**row, "next_step": steps.get(row["id"])} for row in found]

        return JSONResponse(await asyncio.to_thread(read, experiment))

    async def _add_specimen(self, request: Request) -> Response:
        specimen = await _read(request, NewSpecimen)
        await self._ask(request, AddSpecimen(specimen=specimen))
        return JSONResponse({**specimen.model_dump(mode="json"), "pending": True}, status_code=HTTPStatus.ACCEPTED)

    async def _people(self, _: Request) -> Response:
        def read() -> list[dict[str, Any]]:
            found = [{**person.model_dump(mode="json"), "pending": False} for person in self.lab.people.listed()]
            known = {row["id"] for row in found}
            added = [each.change.person for each in self.outbox.waiting() if isinstance(each.change, AddPerson)]
            return found + [_waiting_person(person) for person in added if person.id not in known]

        return JSONResponse(await asyncio.to_thread(read))

    async def _add_person(self, request: Request) -> Response:
        person = await _read(request, NewPerson)
        await self._ask(request, AddPerson(person=person))
        return JSONResponse(_waiting_person(person), status_code=HTTPStatus.ACCEPTED)

    async def _stores(self, _: Request) -> Response:
        return _listed(list((await asyncio.to_thread(self.lab.stores.listed)).values()))


def _waiting_person(person: NewPerson) -> dict[str, Any]:
    """A person that the outbox adds, in the shape of the lab's people: here, and not merged."""
    return {**person.model_dump(mode="json"), "left_at": None, "merged_into": None, "pending": True}


def procedure_requests(acquisition: Acquisition, station_id: str) -> list[LabChangeRequest]:
    """The procedures that an acquisition that ended records in its lab: 1 for each task that ran, with the task's
    specimen as its input, its metadata, and the metadata type version of the acquisition. The request id of each
    comes from the acquisition and the task, so the same acquisition asks for the same procedures."""
    state = acquisition.instrument_state
    choice = state.get("metadata_schema")
    if not isinstance(choice, dict):
        return []
    try:
        schema = MetadataSchemaRef.model_validate({"type_id": choice.get("type_id"), "version": choice.get("version")})
    except ValidationError:
        return []
    plan = state.get("plan")
    found: list[LabChangeRequest] = []
    for task in plan if isinstance(plan, list) else []:
        if not isinstance(task, dict) or not isinstance(task_id := task.get("id"), str):
            continue
        visits = [visit for visit in acquisition.visits if visit.task == task_id and visit.started_at is not None]
        if not visits:
            continue
        results = {visit.result for visit in visits}
        status: ProcedureStatus = (
            "failed"
            if results & {"failed", "interrupted"}
            else "cancelled"
            if "cancelled" in results
            else "done"
            if results == {"completed"}
            else "failed"
        )
        started = min(visit.started_at for visit in visits if visit.started_at is not None)
        ends = [visit.ended_at for visit in visits if visit.ended_at is not None]
        specimen = task.get("specimen")
        specimen_id = specimen.get("id") if isinstance(specimen, dict) else None
        task_metadata = task.get("metadata")
        procedure = NewProcedure(
            type=schema,
            status=status,
            metadata=task_metadata if isinstance(task_metadata, dict) else {},
            performed_by=acquisition.operator.id,
            performed_by_name=acquisition.operator.name,
            started_at=unix_time_us(started),
            ended_at=unix_time_us(max(ends)) if ends else None,
            inputs=[specimen_id] if isinstance(specimen_id, str) else [],
            acquisition=ProcedureAcquisition(
                acquisition_id=str(acquisition.id), task_id=task_id, station_id=station_id
            ),
        )
        request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"voxel:procedure:{acquisition.id}/{task_id}"))
        found.append(
            LabChangeRequest(
                request_id=request_id, operator=acquisition.operator, change=RecordProcedure(procedure=procedure)
            )
        )
    return found


LAB_OUTBOX_SQL = """
-- 1 row per change that the station asks of its lab, sent in the order of seq. The lab applies each 1 time, by its
-- request_id; its answer is kept on the row.
CREATE TABLE lab_outbox (
    seq INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    lab_id TEXT NOT NULL,
    operator_id TEXT NOT NULL,
    operator_name TEXT NOT NULL,
    change_json TEXT NOT NULL CHECK (json_valid(change_json)),
    state TEXT NOT NULL CHECK (state IN ('waiting', 'applied', 'refused', 'not_sent')),
    created_at INTEGER NOT NULL,
    answered_at INTEGER,
    answer_json TEXT CHECK (answer_json IS NULL OR json_valid(answer_json))
) STRICT;
CREATE INDEX lab_outbox_waiting ON lab_outbox(seq) WHERE state = 'waiting';
"""
"""The outbox of a station: its own file, which only the station's server writes."""


LAB_OUTBOX_SCHEMA = DatabaseSchema(
    name="Voxel lab outbox",
    application_id=0x56584C4F,  # ASCII "VXLO"
    migrations=(LAB_OUTBOX_SQL,),
)


_CHANGE: TypeAdapter[LabChange] = TypeAdapter(LabChange)


class LabOutbox:
    """The changes that the station of this computer asks of its lab, in the file at ``path``, which only the
    station's server writes. Each waits until the lab answers, and then keeps the answer: applied or refused. The
    changes that wait when the station moves to another lab are not sent."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._database = Database(path, LAB_OUTBOX_SCHEMA)

    def add(self, asked: Sequence[LabChangeRequest], lab_id: str) -> int:
        """Add each change of ``asked`` for the lab ``lab_id``, in 1 transaction. A change whose request id is in the
        outbox already stays as it is. Give back how many were added."""
        added = 0
        with self._database.transaction() as connection:
            for request in asked:
                cursor = connection.execute(
                    "INSERT INTO lab_outbox (request_id, lab_id, operator_id, operator_name, change_json, state, "
                    "created_at) VALUES (?, ?, ?, ?, ?, 'waiting', ?) ON CONFLICT (request_id) DO NOTHING",
                    (
                        request.request_id,
                        lab_id,
                        request.operator.id,
                        request.operator.name,
                        request.change.model_dump_json(),
                        now(),
                    ),
                )
                added += cursor.rowcount
        return added

    def waiting(self) -> list[LabChangeRequest]:
        """Each change that waits, oldest first."""
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT request_id, operator_id, operator_name, change_json FROM lab_outbox "
                "WHERE state = 'waiting' ORDER BY seq"
            ).fetchall()
        return [
            LabChangeRequest(
                request_id=row[0], operator=Operator(id=row[1], name=row[2]), change=_CHANGE.validate_json(row[3])
            )
            for row in rows
        ]

    def answer(self, answer: LabChangeApplied | LabChangeRefused) -> bool:
        """Keep the lab's answer to a waiting change. ``False`` when no such change waits, such as for an answer that
        came twice."""
        state = "applied" if isinstance(answer, LabChangeApplied) else "refused"
        with self._database.transaction() as connection:
            cursor = connection.execute(
                "UPDATE lab_outbox SET state = ?, answer_json = ?, answered_at = ? "
                "WHERE request_id = ? AND state = 'waiting'",
                (state, answer.model_dump_json(), now(), answer.request_id),
            )
        return cursor.rowcount == 1

    def leave_unsent(self) -> int:
        """Mark each waiting change as not sent: the station moves to another lab. Give back how many."""
        with self._database.transaction() as connection:
            cursor = connection.execute("UPDATE lab_outbox SET state = 'not_sent' WHERE state = 'waiting'")
        return cursor.rowcount


__all__ = [
    "LAB_OUTBOX",
    "LAB_OUTBOX_SCHEMA",
    "LAB_OUTBOX_SQL",
    "PREFIX",
    "LabGateway",
    "LabOutbox",
    "LabRoutes",
    "procedure_requests",
]
