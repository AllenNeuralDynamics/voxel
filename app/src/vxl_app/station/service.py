"""The station service: the program that runs this computer's station (:class:`Station`), serves its routes
(:func:`create_app`) and publishes it on its feed (:class:`StationService`). It runs the instrument and writes the
station's own records, and does no other work."""

from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from http import HTTPStatus
from typing import Self

from fastapi import FastAPI, Request, Response
from rigup.activity import ActivityBusyError
from vxlib.domain.acquisition import Acquisition
from vxlib.domain.machine import station_dir

from vxl.devices.camera.base import resolve_storage
from vxl.errors import StartupError
from vxl.live import LiveLayer, LiveSourceEmission, LiveStreamEnded
from vxl.machine import Machine
from vxl_app.api.feed import FeedPublisher
from vxl_app.api.operations import OperationJournal, interrupt_open
from vxl_app.api.problems import ERROR_STATUSES, PROBLEM_RESPONSES, answer_failures
from vxl_app.api.station import StationStatus, router
from vxl_app.api.transport import Listener, WebSocketTransport
from vxl_app.db.base import RECORDS
from vxl_app.settings import STATION_SERVICE_PORT, StationComputer
from vxl_app.station.acquisitions import StationAcquisitionRecorder
from vxl_app.station.db import LogEntry, StationDatabase
from vxl_app.station.logs import LogJournal
from vxl_app.station.station import Station, StationView

ERROR_STATUSES[ActivityBusyError] = HTTPStatus.CONFLICT
ERROR_STATUSES[StartupError] = HTTPStatus.CONFLICT


def create_app(station: Station, publisher: FeedPublisher, prefix: str) -> FastAPI:
    """The app of the station service: under ``prefix``, the feed of ``publisher`` (``/feed/state``,
    ``/feed/frames``), :data:`router`, and the session instrument routes. Each answer to a
    request that is not a read carries ``Vxl-Feed-Cursor``, the place in the state feed at which the change is
    visible: an RFC 9651 string."""
    app = FastAPI(title=station.info.name, responses=PROBLEM_RESPONSES, redirect_slashes=False)
    app.state.station = station
    app.router.routes.extend(publisher.routes(WebSocketTransport(), prefix))
    app.include_router(router, prefix=prefix)
    answer_failures(app)

    @app.middleware("http")
    async def stamp(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            cursor = publisher.state.snapshot().cursor
            response.headers["Vxl-Feed-Cursor"] = f'"{cursor.stream_id}:{cursor.seq}"'
        return response

    return app


# === Service ===


class StationService:
    """Runs a station as a service from ``async with`` until its end: it opens the station's records, publishes the
    station as feed topics, and serves them and the HTTP operations under :attr:`url`, on ``127.0.0.1`` only. Its 1
    client is its server. ``port`` 0 takes a free port. Entering raises :class:`OSError` when the port is taken,
    before it marks any previous work as interrupted.

    Under ``/api/stations/<id>`` it serves the installed instruments, sessions and their instruments,
    and the state and frame feeds.

    Its feed has the topics of the station's view (:class:`StationView`), of the newest acquisition under
    ``acquisition`` and its report under ``acquisition_report``, the newest log line as ``log``, and each live
    frame as ``frames.<camera>.<layer>``."""

    def __init__(self, settings: StationComputer, *, port: int = STATION_SERVICE_PORT) -> None:
        machine = Machine(settings.machine)
        self.db = StationDatabase(station_dir(settings.id) / RECORDS)
        self.journal = LogJournal(self.db.logs)
        self.recorder = StationAcquisitionRecorder(
            self.db,
            self.journal,
            resolve_root=lambda spec: resolve_storage(machine, spec).target,
        )
        self.station = Station(settings, machine, self.db, self.recorder)
        self._publisher = FeedPublisher(f"stations.{settings.id}")
        self._prefix = f"/api/stations/{settings.id}"
        app = create_app(self.station, self._publisher, self._prefix)
        self._listener = Listener(
            OperationJournal(self.db).wrap(app, prefix=self._prefix, recorded=lambda _: True), port=port
        )
        self._stack = AsyncExitStack()

    @property
    def url(self) -> str:
        """The address of the service, which its server takes as its upstream."""
        return f"http://{self._listener.host}:{self._listener.port}{self._prefix}"

    async def __aenter__(self) -> Self:
        station = self.station
        async with AsyncExitStack() as stack:
            stack.callback(self.db.close)
            # Bind before ending unfinished work. Another Station may still be running.
            await stack.enter_async_context(self._listener)
            await self.db.write(interrupt_open, self.db.operations)
            await self.recorder.initialize()
            await station.record_instruments()
            await stack.enter_async_context(self.journal.capture())
            stack.callback(self._publisher.close)
            self._on_view(station.view.value)
            self._on_acquisition(self.recorder.newest_acquisition.value)
            for teardown in (
                station.view.subscribe(self._on_view),
                station.live.subscribe(self._on_frame),
                self.recorder.newest_acquisition.subscribe(self._on_acquisition),
                self.journal.subscribe(self._on_log),
            ):
                stack.callback(teardown)
            stack.push_async_callback(station.close)  # readers see the station close before their sockets end
            self._stack = stack.pop_all()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._stack.aclose()

    def _on_view(self, view: StationView) -> None:
        self._publisher.publish_model(view)

    def _on_frame(self, emission: LiveSourceEmission | LiveStreamEnded) -> None:
        if isinstance(emission, LiveStreamEnded):
            self._publisher.remove_frames(f"frames.{emission.camera}.{layer}" for layer in LiveLayer)
        elif self.station.view.value.status is StationStatus.ACTIVE:
            camera, layer, frame, position = emission
            self._publisher.publish_frame(f"frames.{camera}.{layer}", frame, position)

    def _on_acquisition(self, acquisition: Acquisition | None) -> None:
        self._publisher.publish_models(
            acquisition=acquisition, acquisition_report=None if acquisition is None else acquisition.report()
        )

    def _on_log(self, entry: LogEntry) -> None:
        self._publisher.publish({"log": entry.model_dump(mode="json")})
