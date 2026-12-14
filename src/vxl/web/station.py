"""The station service: the HTTP routes and the feed of this computer's station and its open instrument. It runs the
instrument and writes the station's own records, and does no other work."""

import contextlib
import hashlib
import json
import typing
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from functools import partial, reduce
from http import HTTPStatus
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Annotated, Any, Literal, NoReturn, Self, cast

from fastapi import APIRouter, Body, FastAPI, Request, Response
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from pydantic import BaseModel, JsonValue
from pydantic_core import to_jsonable_python
from rigup.interface import OperationInfo
from starlette.convertors import Convertor, register_url_convertor
from starlette.exceptions import HTTPException
from starlette.types import Receive, Scope, Send
from vxl_core.acquisition import Acquisition, Operator
from vxl_core.errors import BusyError, NotFoundError, RejectedError, RequestIssueCode
from vxl_core.instrument.base import Instrument, KeyedTopics
from vxl_core.instrument.folder import InstrumentInspection
from vxl_core.instrument.interface import InstrumentInterface, Target, in_state
from vxl_core.live import LiveLayer, LiveSourceEmission, LiveStreamEnded
from vxlib.issues import ErrorInfo, Problem
from vxlib.schema import FrozenModel, RandomId, key_field

from vxl.settings import VoxelSettings
from vxl.station.logs import LogEntry
from vxl.station.records import StationRecords
from vxl.station.station import SessionInfo, Station, StationInfo, StationStatus, StationView
from vxl.web.feed import FeedPublisher, feed_routes
from vxl.web.journal import find_operator, journaled
from vxl.web.listener import Listener
from vxl.web.problems import ProblemDetails
from vxl.web.transport import WebSocketTransport

if TYPE_CHECKING:
    from uuid import UUID

    from vxlib.lifecycle import Teardown
    from vxlib.reactivity import Readable, Subscribable


BUILT_APP = Path(__file__).parent / "static"
"""Where web/station builds the station app; the web server serves it when it is there."""


DEFAULT_PORT = 5600
"""The local port of the station service, when none is given."""


class StationService:
    """Runs a station as a service from ``async with`` until its end: it opens the station, publishes it as feed
    topics, and serves them and the HTTP operations under :attr:`url`, on ``127.0.0.1`` only. Its 1 client is its
    server. ``port`` 0 takes a free port. Entering raises :class:`OSError` when the port is taken, before it opens
    the station.

    Under ``/api/stations/<id>`` it serves the feed sockets (``/feed/state``, ``/feed/frames``), the installed
    instruments (``GET /instruments``, and 1 of them with ``GET /instruments/<name>:inspect``), the session's open and
    close (``POST /session:open`` with the name as ``instrument``, ``POST /session:close``), and the routes of the
    open instrument under ``/instrument``.

    Each answer to a request that is not a read carries ``Vxl-Feed-Cursor``, the place in the state feed at which the
    change is visible."""

    def __init__(
        self,
        settings: VoxelSettings,
        *,
        port: int = DEFAULT_PORT,
        records: StationRecords | None = None,
    ) -> None:
        self.station = Station(settings, records=records)
        info = self.station.info
        self._publisher = FeedPublisher(f"stations.{info.id}")
        self._topics: StationTopics | None = None
        self._router: tuple[UUID, InstrumentRouter] | None = None
        self._prefix = f"/api/stations/{info.id}"
        app = FastAPI(title=info.name, responses=ProblemDetails.described(), redirect_slashes=False)
        ProblemDetails.install(app)
        app.router.routes.extend(feed_routes(self._publisher, WebSocketTransport(), self._prefix))
        app.add_api_route(f"{self._prefix}/instruments", self._instruments, methods=["GET"])
        app.add_api_route(f"{self._prefix}/instruments/{{name}}:inspect", self._inspect, methods=["GET"])
        app.add_api_route(f"{self._prefix}/session:open", self._open, methods=["POST"])
        app.add_api_route(f"{self._prefix}/session:close", self._close, methods=["POST"], status_code=204)
        app.mount(f"{self._prefix}/instrument", self._instrument)
        app.middleware("http")(self._stamp)
        records = self.station.records
        recorded = journaled(
            app,
            journal=records.operations,
            prefix=self._prefix,
            recorded=lambda _: True,
        )
        self._listener = Listener(recorded, port=port)

    @property
    def url(self) -> str:
        """The address of the service, which its server takes as its upstream."""
        return f"http://{self._listener.host}:{self._listener.port}{self._prefix}"

    async def __aenter__(self) -> Self:
        # The address comes first. When it is taken, this station runs already, and a second open would end the
        # acquisition that runs there.
        await self._listener.__aenter__()
        try:
            await self.station.open()
        except BaseException:
            await self._listener.__aexit__(None, None, None)
            raise
        self._topics = StationTopics(
            self.station.info, self.station.view, self.station.live, self.station.records, self._publisher
        )
        await self._topics.show_newest()
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        try:
            await self.station.close()  # readers see the station close before their sockets end
        finally:
            if self._topics is not None:
                self._topics.close()
            self._publisher.close()
            await self._listener.__aexit__(kind, error, trace)

    async def _instruments(self) -> dict[str, InstrumentInspection]:
        """Each installed instrument, with whether its folder is in order and the problems found in it."""
        return {name: folder.inspection() for name, folder in self.station.discover_instruments().items()}

    async def _inspect(self, name: str) -> InstrumentInspection:
        """1 installed instrument, as :meth:`_instruments` gives it, with the content of its 3 files as read."""
        return self.station.inspect(name).inspection(files=True)

    async def _open(self, instrument: Annotated[str, Body(embed=True)]) -> SessionInfo:
        """Open an installed instrument as the station's session."""
        return await self.station.open_session(instrument)

    async def _close(self) -> None:
        """Close the open session."""
        session = self.station.view.value.session
        if session is None:
            raise BusyError("No instrument session is open.")
        await self.station.close_session(session.info.id)

    async def _instrument(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass a request on to the routes of the open instrument. They are made at the first request of a session."""
        if scope["type"] != "http":
            return
        view = self.station.view.value
        if view.session is None or view.status is not StationStatus.ACTIVE:
            raise BusyError("No instrument session is open.")
        session_id = view.session.info.id
        if self._router is None or self._router[0] != session_id:
            lease = partial(self.station.instrument, session_id)
            async with lease() as instrument:
                self._router = (session_id, InstrumentRouter(instrument, lease=lease))
        await self._router[1](scope, receive, send)

    async def _stamp(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Add ``Vxl-Feed-Cursor`` to the answer of each request that is not a read: an RFC 9651 string."""
        response = await call_next(request)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            cursor = self._publisher.snapshot().cursor
            response.headers["Vxl-Feed-Cursor"] = f'"{cursor.stream_id}:{cursor.seq}"'
        return response


_MISSING = object()


_SPLIT_BY_FIELD = ("state", "default_state")
"""The fields of the instrument view that are 1 topic for each of their own fields."""


class StationTopics:
    """Publishes a station as topics: what changed in its view, each live frame under its camera and layer, the
    newest acquisition, and the newest log line. The newest acquisition is the one created last: a save of an older
    one, such as an unfinished run ended as interrupted at startup, does not replace it. A change of session
    publishes every topic again as 1 full message. The caller closes the publisher."""

    def __init__(
        self,
        info: StationInfo,
        view: "Readable[StationView]",
        live: "Subscribable[LiveSourceEmission | LiveStreamEnded]",
        records: StationRecords,
        publisher: FeedPublisher,
    ) -> None:
        self._info = info
        self._publisher = publisher
        self._view = view.value
        self._parts = self._view_parts(info, self._view)
        self._records = records
        self._shown: Acquisition | None = None
        self._acquisition: dict[str, JsonValue] = {}
        self._log: dict[str, JsonValue] = {}
        publisher.replace(self._as_json(info, self._view, self._parts))
        self._teardowns: list[Teardown] = [
            view.subscribe(self._on_view),
            live.subscribe(self._on_frame),
            records.acquisitions.subscribe(self._on_acquisition),
            records.logs.subscribe(self._on_log),
        ]

    @classmethod
    def view_topics(cls, info: StationInfo, view: StationView) -> dict[str, JsonValue]:
        """Every topic of a station view, with its value as JSON. A topic is a field of the view. The instrument's
        states are split by field, and their profiles by id. A device is 1 topic for its interface and 1 for each
        property. A field of the instrument view marked with :class:`KeyedTopics` is 1 topic for each key. A field
        that is ``None`` has no topic."""
        return cls._as_json(info, view, cls._view_parts(info, view))

    def close(self) -> None:
        """Stop publishing."""
        for teardown in self._teardowns:
            teardown()
        self._teardowns = []

    def _on_view(self, view: StationView) -> None:
        before, self._view = self._view, view
        last, self._parts = self._parts, self._view_parts(self._info, view)
        if (before.session and before.session.info.id) != (view.session and view.session.info.id):
            self._publisher.replace({**self._as_json(self._info, view, self._parts), **self._acquisition, **self._log})
        else:
            self._publisher.publish(self._as_json(self._info, view, self._changes(last, self._parts)))

    def _on_frame(self, emission: LiveSourceEmission | LiveStreamEnded) -> None:
        if isinstance(emission, LiveStreamEnded):
            self._publisher.remove_frames(f"instrument.frames.{emission.camera}.{layer}" for layer in LiveLayer)
            return
        camera, layer, frame, position = emission
        if self._view.status is StationStatus.ACTIVE:
            self._publisher.publish_frame(f"instrument.frames.{camera}.{layer}", frame, position)

    async def show_newest(self) -> None:
        """Publish the newest stored acquisition, as if it had just been saved. The topics start with none, since
        the store tells only of saves."""
        if (newest := await self._records.acquisitions.newest()) is not None:
            self._on_acquisition(newest)

    def _on_acquisition(self, acquisition: Acquisition) -> None:
        shown = self._shown
        if shown is not None and acquisition.id != shown.id and acquisition.created_at < shown.created_at:
            return
        self._shown = acquisition
        last, self._acquisition = self._acquisition, self._acquisition_topics(acquisition)
        self._publisher.publish(self._changes(last, self._acquisition))

    def _on_log(self, entry: LogEntry) -> None:
        self._log = {"log": entry.model_dump(mode="json")}
        self._publisher.publish(self._log)

    @staticmethod
    def _view_parts(info: StationInfo, view: StationView) -> dict[str, object]:
        """Each topic of the view with the object that it shows. An unchanged part of the view is the same object as
        before, so 2 results compare fast."""
        parts: dict[str, object] = {
            "station": info,
            "status": view.status,
            "fault": view.fault,
        }
        if view.session is not None:
            parts["session"] = view.session.info
            for name, value in view.session.instrument:
                if name in _SPLIT_BY_FIELD:
                    for field, part in value:
                        if field == "profiles":
                            parts.update({f"instrument.{name}.profiles.{key}": item for key, item in part.items()})
                        else:
                            parts[f"instrument.{name}.{field}"] = part
                elif name == "devices":
                    for device_id, device in value.items():
                        topic = f"instrument.devices.{device_id}"
                        parts[f"{topic}.interface"] = device.interface
                        parts.update({f"{topic}.props.{prop}": item for prop, item in device.props.items()})
                elif StationTopics._keyed(type(view.session.instrument), name):
                    parts.update({f"instrument.{name}.{key}": item for key, item in value.items()})
                else:
                    parts[f"instrument.{name}"] = value
        return {topic: part for topic, part in parts.items() if part is not None}

    @staticmethod
    def _keyed(view_cls: type[BaseModel], name: str) -> bool:
        """Whether field ``name`` of the instrument view is marked with :class:`KeyedTopics`."""
        return any(isinstance(mark, KeyedTopics) for mark in view_cls.model_fields[name].metadata)

    @staticmethod
    def _changes[T](last: Mapping[str, T], now: Mapping[str, T]) -> dict[str, T | None]:
        """The topics of ``now`` whose value differs from ``last``, and ``None`` for each topic that is gone."""
        changed = {
            topic: value
            for topic, value in now.items()
            if (old := last.get(topic, _MISSING)) is not value and old != value
        }
        return {**changed, **dict.fromkeys(last.keys() - now.keys())}

    @classmethod
    def _as_json(cls, info: StationInfo, view: StationView, parts: Mapping[str, object]) -> dict[str, JsonValue]:
        """The value of each of ``parts`` as JSON, written by the view's own serializer: after ``instrument.``, a
        topic's name is its path in the instrument view."""
        topics: dict[str, JsonValue] = {}
        for topic, part in parts.items():
            if part is None:
                topics[topic] = None
            elif topic == "station":
                topics[topic] = info.model_dump(mode="json")
            elif topic == "session":
                topics[topic] = cls._dump(view, "session", "info")
            elif topic.startswith("instrument."):
                topics[topic] = cls._dump(view, "session", "instrument", *topic.split(".")[1:])
            else:
                topics[topic] = cls._dump(view, topic)
        return topics

    @staticmethod
    def _dump(view: StationView, *path: str) -> JsonValue:
        include = reduce(lambda inner, name: {name: inner}, reversed(path), cast("Any", True))
        value: Any = view.model_dump(mode="json", include=include)
        for name in path:
            value = value[name]
        return value

    @staticmethod
    def _acquisition_topics(acquisition: Acquisition) -> dict[str, JsonValue]:
        """An acquisition as topics, in the form of ``acquisition.json``: 1 topic for each field, and 1 for each
        visit."""
        fields = acquisition.for_readers()
        visits = fields.pop("visits")
        return {
            **{f"acquisition.{field}": value for field, value in fields.items() if value is not None},
            **{f"acquisition.visits.{index}": visit for index, visit in enumerate(visits)},
        }


type Lease = Callable[[], AbstractAsyncContextManager[Instrument[Any, Any, Any]]]
"""Gives the instrument for the time of 1 operation."""


type Endpoint = Callable[[Request], Awaitable[Response]]


class _KeyConvertor(Convertor[str]):
    """A key in a path: anything but ``/`` and ``:``."""

    regex = "[^/:]+"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return value


register_url_convertor("key", _KeyConvertor())


class InstrumentRouter(APIRouter):
    """The HTTP routes of 1 open instrument: 1 for each operation of its kind, the reads of each state resource, its
    devices, ``/interface`` and ``/openapi.json``. ``lease`` gives the instrument for the time of 1 operation; without
    it, each operation uses ``instrument`` itself. The app that includes these routes answers their failures:
    ``ProblemDetails.install(app)``."""

    def __init__(self, instrument: Instrument[Any, Any, Any], *, lease: Lease | None = None) -> None:
        super().__init__(responses=ProblemDetails.described(), redirect_slashes=False)
        self._kind = type(instrument)
        self._name = instrument.name
        self._view = instrument.view
        self._interface = HttpInstrumentInterface.of(instrument.interface, self._kind.state_cls)
        self._lease: Lease = lease or (lambda: contextlib.nullcontext(instrument))
        self._schemas: dict[str, Any] = {}
        self._filled = {name: self._operators(name) for name in self._interface.operations}
        self._interface = self._interface.model_copy(
            update={
                "operations": {
                    name: info.model_copy(update={"params": self._without(info.params, self._filled[name])})
                    for name, info in self._interface.operations.items()
                }
            }
        )
        resources: set[str] = set()
        for info in self._interface.operations.values():
            path = info.path
            if info.key is not None:  # the key convertor never takes in a ``:verb``
                path = path.replace(f"{{{info.key}}}", f"{{{info.key}:key}}")
            endpoint, extra, status = self._operation(info)
            self.add_api_route(
                path,
                endpoint,
                methods=[info.method],
                status_code=status,
                summary=info.label,
                description=info.desc or "",
                openapi_extra=extra,
            )
            if info.intent in ("create", "update", "delete") and info.resource:
                resources.add(info.resource)
        for resource in sorted(resources):
            self._add_reads(resource)
        self.add_api_route("/devices/{device_id:key}", self._device, methods=["GET"])
        self.add_api_route("/devices/{device_id:key}", self._set_device, methods=["PATCH"])
        self.add_api_route("/devices/{device_id:key}:{operation:key}", self._run_device, methods=["POST"])
        self.add_api_route("/interface", self._described, methods=["GET"])
        self.add_api_route("/openapi.json", self._page, methods=["GET"], include_in_schema=False)

    def _operation(self, info: OperationInfo) -> tuple[Endpoint, dict[str, Any], int]:
        """The endpoint of 1 operation, its details for the API page, and its success status."""
        state = self._kind.state_cls
        standard = info.intent in ("create", "update", "delete")
        target = Target.of(state, info.resource) if standard and info.resource else None
        on_state = info.resource is not None and in_state(state, info.resource)
        filled = self._filled[info.name]

        async def endpoint(request: Request) -> Response:
            args = self._query(request, info) if info.intent == "query" else await self._body(request)
            if filled:
                operator = find_operator(request).model_dump()
                args.update(dict.fromkeys(filled, operator))
            if info.key is not None and info.intent != "create":
                key = request.path_params[info.key]
                if on_state and info.resource is not None and info.intent in ("update", "delete"):
                    self._precondition(request, self._found(info.resource, key))
                args[info.key] = key
            elif info.intent == "update" and info.resource:
                self._precondition(request, self._at(info.resource))
            async with self._lease() as instrument:
                result = await instrument.execute(info.name, args)
            return self._answer(request, info, target, args, result)

        returns_nothing = info.returns.get("type") == "null"
        status = {"create": 201, "update": 200, "delete": 204}.get(info.intent, 204 if returns_nothing else 200)
        extra: dict[str, Any] = {"operationId": info.name}
        params = self._moved(info.params)
        properties: dict[str, Any] = params.get("properties", {})
        required: list[str] = params.get("required", [])
        if info.key is not None and info.intent != "create":
            key_schema = properties.pop(info.key, {"type": "string"})
            params["required"] = [name for name in required if name != info.key]
            extra["parameters"] = [{"name": info.key, "in": "path", "required": True, "schema": key_schema}]
        if info.intent == "query":
            extra.setdefault("parameters", []).extend(
                {
                    "name": name,
                    "in": "query",
                    "required": name in required,
                    "content": {"application/json": {"schema": schema}},
                }
                if self._takes_json(schema)
                else {"name": name, "in": "query", "required": name in required, "schema": schema}
                for name, schema in properties.items()
            )
        elif properties:
            extra["requestBody"] = {"required": True, "content": {"application/json": {"schema": params}}}
        answer: dict[str, Any] = {"description": info.label}
        if status != HTTPStatus.NO_CONTENT:
            shown = target.item.model_json_schema() if target and info.intent in ("create", "update") else info.returns
            answer["content"] = {"application/json": {"schema": self._moved(shown)}}
        extra["responses"] = {str(status): answer}
        return endpoint, extra, status

    def _answer(
        self, request: Request, info: OperationInfo, target: Target | None, args: dict[str, Any], result: object
    ) -> Response:
        if info.intent == "create" and info.resource and target:
            new = next(value for name, value in args.items() if name != info.key)
            key = args[info.key] if info.key else new[key_field(target.item)]
            location = f"{request.scope.get('root_path', '')}/state/{info.resource.replace('.', '/')}/{key}"
            return self._tagged(self._item(self._at(info.resource), str(key)), 201, {"Location": location})
        if info.intent == "update" and info.resource:
            here = self._at(info.resource)
            return self._tagged(self._item(here, str(args[info.key])) if info.key else here)
        if result is None:
            return Response(status_code=204)
        return JSONResponse(self._dump(result))

    def _add_reads(self, resource: str) -> None:
        """The reads of 1 state resource: the whole of it, and each item when it is a collection."""
        path = "/state/" + resource.replace(".", "/")

        async def whole(request: Request) -> Response:
            return self._read(request, self._at(resource))

        self.add_api_route(path, whole, methods=["GET"], operation_id=f"get_{resource}")
        if Target.of(self._kind.state_cls, resource).key is None:
            return

        async def one(request: Request, key: str) -> Response:
            return self._read(request, self._found(resource, key))

        self.add_api_route(path + "/{key:key}", one, methods=["GET"], operation_id=f"get_{resource}_item")

    async def _device(self, request: Request, device_id: str) -> Response:
        return self._read(request, self._known(device_id))

    async def _set_device(self, request: Request, device_id: str) -> Response:
        """Set properties of a device, through the instrument: it decides whether the device may be used now."""
        self._precondition(request, self._known(device_id))
        async with self._lease() as instrument:
            results = await instrument.set_device_properties(device_id, await self._body(request))
        if not results.is_ok:
            raise RejectedError(
                [self._refusal(device_id, name, r.error) for name, r in results.results.items() if r.error is not None]
            )
        return JSONResponse(self._dump(results))

    async def _run_device(self, request: Request, device_id: str, operation: str) -> Response:
        """Run an operation of a device, through the instrument."""
        if operation not in self._known(device_id).interface.operations:
            raise NotFoundError(f"'{device_id}' has no operation '{operation}'.")
        async with self._lease() as instrument:
            result = await instrument.execute_device_command(device_id, operation, kwargs=await self._body(request))
        if result.error is not None:
            raise RejectedError([self._refusal(device_id, operation, result.error)])
        value = result.unwrap()
        return Response(status_code=204) if value is None else JSONResponse(self._dump(value))

    def _operators(self, operation: str) -> frozenset[str]:
        """The arguments of ``operation`` that name who asks: typed :class:`Operator`. The routes fill them from the
        request, never from the body."""
        hints = typing.get_type_hints(getattr(self._kind, operation))
        return frozenset(name for name, hint in hints.items() if name != "return" and hint is Operator)

    @staticmethod
    def _without(params: dict[str, Any], names: frozenset[str]) -> dict[str, Any]:
        """The schema ``params`` without the arguments ``names``."""
        if not names:
            return params
        properties = {key: value for key, value in params.get("properties", {}).items() if key not in names}
        required = [key for key in params.get("required", []) if key not in names]
        return {**params, "properties": properties, "required": required}

    async def _described(self) -> JSONResponse:
        return JSONResponse(self._interface.model_dump(mode="json"))

    async def _page(self) -> JSONResponse:
        """The API page of these routes, with the models that the operations name."""
        page = get_openapi(title=self._name, version="1", routes=self.routes)
        page.setdefault("components", {}).setdefault("schemas", {}).update(self._schemas)
        return JSONResponse(page)

    def _known(self, device_id: str) -> Any:
        devices = self._view.value.devices
        if device_id not in devices:
            raise NotFoundError(f"No device '{device_id}'.")
        return devices[device_id]

    def _at(self, resource: str) -> object:
        here: object = self._view.value.state
        for name in resource.split("."):
            here = getattr(here, name)
        return here

    def _found(self, resource: str, key: str) -> object:
        found = self._item(self._at(resource), key)
        if found is None:
            raise NotFoundError(f"No '{key}' in {resource}.")
        return found

    def _moved(self, written: dict[str, Any]) -> dict[str, Any]:
        """``written`` with its ``$defs`` kept for the API page and its references pointed there."""
        moved = json.loads(json.dumps(written).replace('"#/$defs/', '"#/components/schemas/'))
        self._schemas |= moved.pop("$defs", {})
        return moved

    @staticmethod
    def _item(collection: object, key: str) -> object | None:
        if isinstance(collection, Mapping):
            return collection.get(key)
        if isinstance(collection, list | tuple):
            for item in collection:
                if isinstance(item, BaseModel) and str(getattr(item, key_field(type(item)))) == key:
                    return item
        return None

    @staticmethod
    def _refusal(device_id: str, name: str, error: tuple[ErrorInfo, ...]) -> Problem:
        """A device's refusal of the property or operation ``name``, at ``name``, with the device's error as the
        cause."""
        return Problem(code=RequestIssueCode.REJECTED, msg=f"'{device_id}' refused '{name}'.", loc=(name,), cause=error)

    @classmethod
    def _dump(cls, value: object) -> object:
        """``value`` as JSON: a model as the feed writes it, and a plain value, such as an id or a time, as text."""
        if isinstance(value, BaseModel):
            return value.model_dump(mode="json")
        if isinstance(value, list | tuple):
            return [cls._dump(item) for item in value]
        if isinstance(value, Mapping):
            return {str(key): cls._dump(item) for key, item in value.items()}
        return to_jsonable_python(value)

    @classmethod
    def _etag(cls, value: object) -> str:
        """A strong entity tag of ``value``: a hash of its JSON."""
        text = json.dumps(cls._dump(value), sort_keys=True, separators=(",", ":"))
        return '"' + hashlib.sha256(text.encode()).hexdigest()[:20] + '"'

    @classmethod
    def _tagged(cls, value: object, status: int = 200, headers: dict[str, str] | None = None) -> JSONResponse:
        tagged = {"ETag": cls._etag(value), **(headers or {})}
        return JSONResponse(cls._dump(value), status_code=status, headers=tagged)

    @classmethod
    def _matches(cls, header: str | None, value: object) -> bool:
        """Whether an ``If-Match`` or ``If-None-Match`` header names the current version of ``value``."""
        if header is None:
            return False
        tags = {tag.strip() for tag in header.split(",")}
        return "*" in tags or cls._etag(value) in tags or ("W/" + cls._etag(value)) in tags

    @classmethod
    def _read(cls, request: Request, value: object) -> Response:
        """``value`` with its ``ETag``, or ``304`` when ``If-None-Match`` names it."""
        if cls._matches(request.headers.get("if-none-match"), value):
            return Response(status_code=304, headers={"ETag": cls._etag(value)})
        return cls._tagged(value)

    @classmethod
    def _precondition(cls, request: Request, current: object) -> None:
        """Refuse with ``412`` when ``If-Match`` names a version other than ``current`` (RFC 9110 §13.1.1)."""
        header = request.headers.get("if-match")
        if header is not None and not cls._matches(header, current):
            raise HTTPException(412, f"Changed since {header}: read it again and resend.")

    @classmethod
    async def _body(cls, request: Request) -> dict[str, Any]:
        """The arguments in the body. ``NaN`` and ``Infinity`` are not JSON (RFC 8259 §6) and are refused."""
        written = await request.body()
        if not written:
            return {}
        try:
            body = json.loads(written, parse_constant=cls._not_json)
        except (ValueError, RecursionError) as error:
            raise RejectedError("The body is not JSON.") from error
        if not isinstance(body, dict):
            raise RejectedError("The body is a JSON object of arguments.")
        return body

    @staticmethod
    def _not_json(constant: str) -> NoReturn:
        raise ValueError(f"{constant} is not a JSON value")

    @classmethod
    def _query(cls, request: Request, info: OperationInfo) -> dict[str, Any]:
        """The query string as arguments: a name given more than once becomes a list, and a parameter that takes an
        object or a list of objects comes as 1 JSON value, as OpenAPI's ``content: application/json`` describes it.
        The operation's schema decides which parameters are JSON, never the text. Refuse JSON that does not parse."""
        declared: dict[str, Any] = info.params.get("properties", {})
        found: dict[str, Any] = {}
        for name, value in request.query_params.multi_items():
            if cls._takes_json(declared.get(name, {})):
                try:
                    found[name] = json.loads(value, parse_constant=cls._not_json)
                except (ValueError, RecursionError) as error:
                    raise RejectedError(f"'{name}' is not JSON.", loc=(name,)) from error
            elif name in found:
                found[name] = [*found[name], value] if isinstance(found[name], list) else [found[name], value]
            else:
                found[name] = value
        return found

    @classmethod
    def _takes_json(cls, schema: Mapping[str, Any]) -> bool:
        """Whether a parameter of ``schema`` holds an object, a list of objects, or either as an option."""
        if "$ref" in schema or schema.get("type") == "object":
            return True
        if schema.get("type") == "array":
            return cls._takes_json(schema.get("items", {}))
        return any(cls._takes_json(option) for option in schema.get("anyOf", []))


class HttpOperationInfo(OperationInfo):
    """An operation with how a client reaches it over HTTP: the method, and the path under the instrument's routes. A
    ``{name}`` in the path is the argument ``name``."""

    method: Literal["GET", "POST", "PATCH", "DELETE"]
    path: str

    @classmethod
    def of(cls, info: OperationInfo, state: type[BaseModel]) -> Self:
        """``info`` with its route. Standard intents follow Google AIP-133 to 135: create is ``POST`` on the
        collection, update ``PATCH``, delete ``DELETE``. Others are custom methods (AIP-136) at ``<target>:<verb>``:
        ``GET`` for a query, ``POST`` for an action or a failsafe. A target in ``state`` goes under ``/state``; another
        target, such as ``preview``, is a noun of its own, and ``instrument`` when the operation names none."""
        target = info.resource or "instrument"
        base = f"/state/{target.replace('.', '/')}" if in_state(state, target) else f"/{target}"
        item = f"{base}/{{{info.key}}}" if info.key and info.intent != "create" else base
        verb = info.verb or info.name
        method: Literal["GET", "POST", "PATCH", "DELETE"]
        match info.intent:
            case "create":
                method, path = "POST", base
            case "update":
                method, path = "PATCH", item
            case "delete":
                method, path = "DELETE", item
            case "query":
                method, path = "GET", f"{item}:{verb}"
            case "action" | "failsafe":
                method, path = "POST", f"{item}:{verb}"
        return cls(**info.model_dump(), method=method, path=path)


class HttpInstrumentInterface(FrozenModel):
    """An :class:`InstrumentInterface` with the HTTP route of each operation. No 2 operations share a route."""

    id: RandomId
    kind: str
    operations: dict[str, HttpOperationInfo]
    view: dict[str, Any]

    @classmethod
    def of(cls, interface: InstrumentInterface, state: type[BaseModel]) -> Self:
        """``interface`` with its routes, for a kind whose state model is ``state``. Raise ``TypeError`` when 2
        operations make 1 route."""
        operations = {name: HttpOperationInfo.of(info, state) for name, info in interface.operations.items()}
        taken: dict[tuple[str, str], str] = {}
        for name, operation in operations.items():
            route = (operation.method, operation.path)
            if route in taken:
                raise TypeError(f"{interface.kind}.{name} and .{taken[route]} both make {route[0]} {route[1]}")
            taken[route] = name
        return cls(**interface.model_dump(exclude={"operations"}), operations=operations)


__all__ = [
    "BUILT_APP",
    "DEFAULT_PORT",
    "HttpInstrumentInterface",
    "HttpOperationInfo",
    "InstrumentRouter",
    "StationService",
    "StationTopics",
]
