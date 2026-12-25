"""Build and run the Voxel web server for this computer.

Each server fronts a local Station, a Hub, or both. A Station with a remote Hub reads a local replica
and forwards changes over its uplink. Browsers use the same API in each configuration.
"""

import argparse
import asyncio
import logging
import os
from collections.abc import AsyncGenerator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from http import HTTPStatus
from importlib import metadata
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send
from vxlib.domain.machine import load_voxel_env, station_dir
from vxlib.lifecycle import end_with_parent

from vxl_app.api.feed import FeedPublisher
from vxl_app.api.operations import interrupt_open
from vxl_app.api.problems import PROBLEM_RESPONSES, answer_failures
from vxl_app.api.station import router as station_operations
from vxl_app.api.transport import Listener, Transport, WebSocketTransport
from vxl_app.hub.db import HubDatabase, HubReader, HubReplica, hub_database
from vxl_app.server import routes
from vxl_app.server.hub import (
    ToHub,
    answer_hub,
    changes,
    create_hub_app,
    create_remote_hub_app,
    reads,
)
from vxl_app.server.outbox import HUB_OUTBOX, StationOutbox
from vxl_app.server.outbox import directory as station_directory
from vxl_app.server.stations import LocalProxy, StationClient, Stations
from vxl_app.server.uplink import HubConnection, StationUplinks, uplink_router
from vxl_app.settings import (
    HUB_ENV_NAME,
    HUB_PREFIX,
    HubAddress,
    HubComputer,
    HubSettings,
    NodesComputer,
    StationComputer,
    VoxelSettings,
    station_service_address,
)

_API = "/api"
"""Every path of a service is under it. The other paths belong to the web app."""


BUILT_APP = Path(__file__).parent / "static"
"""Static assets for Hub, Station and Live built by web/app."""


def api_schema() -> dict[str, Any]:
    """Describe the Hub, history and fixed Station routes without opening an instrument session."""
    contract = FastAPI(title="Voxel", responses=PROBLEM_RESPONSES, generate_unique_id_function=lambda route: route.name)
    contract.include_router(routes.router)
    for resource in (station_operations, station_directory):
        contract.include_router(resource, prefix=routes.STATION_PREFIX, dependencies=[Depends(routes.get_station)])
    for resource in (reads, changes):
        contract.include_router(resource, prefix=HUB_PREFIX)
    return contract.openapi()


class _Server(FastAPI):
    def openapi(self) -> dict[str, Any]:
        """Expose the same schema as the SDK, including routes behind mounts and proxies."""
        if self.openapi_schema is None:
            self.openapi_schema = api_schema()
        return self.openapi_schema


def create_app(
    settings: StationComputer | HubComputer,
    *,
    hub: HubDatabase | HubReplica,
    stations: Path,
    station: str | None = None,
    data: Path | None = None,
    token: str | None = None,
    web: Path | None = None,
    transport: Transport | None = None,
) -> FastAPI:
    """The app of the server of 1 computer, with the parts that ``settings`` turns on. Its lifespan runs them.
    ``hub`` is the hub's records that the computer uses: its own hub's, or its replica of a hub on another computer.
    ``stations`` is the ``stations/`` folder of the Voxel home, with the records of each station. ``station`` is the
    address of this computer's station service, such as ``http://127.0.0.1:5600/api/stations/<id>``, with image files
    in ``data``. ``token`` proves this computer's station to a hub on another computer. ``app.state.stations`` is
    every station that the server reaches.

    The app serves:

    - ``GET /api``: the version of Voxel that the server runs;
    - ``GET /api/stations`` and the routes of each station under ``/api/stations/<id>``
      (:data:`routes.router`), and with its own hub, the uplinks of its stations;
    - every other path under ``/api``: the hub's routes, else ``404``;
    - every path outside ``/api``: the web app in ``web``, when given, so that its pages can have addresses such as
      ``/stations/<id>/run``."""
    transport = transport or WebSocketTransport()
    local_settings = settings if station is not None else None
    if local_settings is not None and not isinstance(local_settings, StationComputer):
        raise ValueError("A local Station service requires Station settings.")
    directory = Stations(hub, stations, local_settings)
    local = directory.local
    proxy = _local_proxy(local, station, hub, data) if local and station is not None else None
    uplinks: StationUplinks | None = None
    uplink: HubConnection | None = None
    hub_app: ASGIApp
    if isinstance(hub, HubDatabase):
        if not isinstance(own := settings.hub, HubSettings):
            raise ValueError("The hub of voxel.yaml is on another computer.")
        hub_app = create_hub_app(hub)
        uplinks = StationUplinks(hub, name=own.name, app=hub_app, stations=directory, transport=transport)
        to_hub: ToHub | None = partial(answer_hub, hub_app, station_id=local.id) if local else None
    elif local is None:
        raise ValueError("a replica of a hub on another computer needs the station of this computer")
    else:
        if not isinstance(joined := settings.hub, HubAddress):
            raise ValueError("A replica of a hub needs the address of the hub's server in voxel.yaml.")
        uplink = HubConnection(joined.address, local, hub, token=token, transport=transport)
        to_hub = uplink.ask_hub
        hub_app = create_remote_hub_app(hub, to_hub)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        async with AsyncExitStack() as stack:
            stack.callback(hub.close)
            if uplinks is not None:
                records = uplinks.hub
                await records.write(interrupt_open, records.operations)
                if isinstance(settings, StationComputer):
                    await records.write(records.stations.add_local, settings.id, settings.station.name)
            stack.push_async_callback(directory.close)
            if proxy is not None:
                await stack.enter_async_context(proxy.serve())
                if to_hub is not None:
                    sending = asyncio.create_task(proxy.outbox.send_outbox(to_hub))
                    stack.push_async_callback(_stop, sending)
            if uplink is not None:
                await stack.enter_async_context(uplink)
            stack.callback(hub_feed.close)
            sync = asyncio.create_task(directory.synchronize(hub_feed))
            stack.push_async_callback(_stop, sync)
            yield

    hub_feed = FeedPublisher("")
    app = _Server(title="Voxel", lifespan=lifespan, responses=PROBLEM_RESPONSES, redirect_slashes=False)
    app.state.stations = directory
    if uplinks is not None:
        app.include_router(uplink_router(uplinks))
    app.router.routes.extend(routes.feed_sockets(directory, transport))
    app.router.routes.extend(transport.serve(f"{_API}/feed/state", hub_feed.state.write_to))
    app.include_router(routes.router)
    app.add_api_route(_API, _answers, methods=["GET"])
    app.router.routes.append(Mount(HUB_PREFIX, app=hub_app))
    if web is not None:
        app.mount("/", AppFiles(directory=web, html=True, check_dir=False))
    answer_failures(app)
    return app


def _local_proxy(local: StationClient, station: str, hub: HubReader, data: Path | None) -> LocalProxy:
    prefix = urlsplit(station).path.rstrip("/")
    if not prefix.startswith(f"{_API}/stations/"):
        raise ValueError(f"'{station}' is no address of a station service: its path is {_API}/stations/<id>")
    if prefix.rsplit("/", 1)[1] != local.id:
        raise ValueError(f"'{station}' is not the station of voxel.yaml, whose id is {local.id}.")
    outbox = StationOutbox(local.id, hub=hub, outbox=local.history.path.parent / HUB_OUTBOX)
    if data is not None:
        local.files = Files(directory=data, check_dir=False)
    return LocalProxy(local, station, outbox)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def _answers() -> dict[str, str]:
    """This is a Voxel server, of this version: ``vxl start`` asks it before it starts one."""
    return {"voxel": metadata.version("vxl-app")}


class Files(StaticFiles):
    """The files of a folder, read-only. While the folder does not exist, every path answers ``404``."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        await super().__call__(scope, receive, send)

    async def check_config(self) -> None:
        """Accept a folder that does not exist yet, such as a store before the first acquisition."""


class AppFiles(Files):
    """The files of a single-page web app: a path that is no file gets ``index.html``, so that the app's own routes
    load."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != HTTPStatus.NOT_FOUND:
                raise
            return await super().get_response("index.html", scope)


async def serve() -> None:
    """Run the server of this computer until the program is stopped. ``voxel.yaml`` and the Voxel home say all that
    it runs, so the program takes no flags, and any program can start it."""
    load_voxel_env()  # the station's token for a hub on another computer
    settings = VoxelSettings.load()
    if isinstance(settings, NodesComputer):
        raise SystemExit("voxel.yaml runs nodes, and a node computer runs no server.")
    server = settings.server
    local = isinstance(settings, StationComputer)
    app = create_app(
        settings,
        hub=hub_database(settings),
        stations=station_dir(settings.id).parent,
        station=station_service_address(settings.id) if local else None,
        data=settings.machine.store if local else None,
        token=os.environ.get(HUB_ENV_NAME) or None,
        web=server.web or (BUILT_APP if (BUILT_APP / "index.html").is_file() else None),
    )
    async with Listener(app, host=str(server.host), port=server.port):
        await asyncio.Event().wait()


def main(argv: Sequence[str] | None = None) -> None:
    about = "The web front of a Voxel computer. It takes no flags: voxel.yaml in the Voxel home says what it runs."
    argparse.ArgumentParser(prog="vxl-server", description=about).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    end_with_parent()
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        return
