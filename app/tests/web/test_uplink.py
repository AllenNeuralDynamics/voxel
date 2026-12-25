"""The uplink: a station's server dials the hub's server, joins with a code, and the hub passes operations on, reads
the station's feed and replicates its records."""

import asyncio
import itertools
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from importlib.metadata import version
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from vxl_app.api.feed import FEED_CLOSED, FrameMessage
from vxl_app.api.operations import IDEMPOTENCY_KEY_HEADER, OperationRequest, OperationResponse
from vxl_app.api.transport import Listener, MemoryTransport, WebSocketTransport
from vxl_app.hub.db import HubDatabase, HubReplica
from vxl_app.hub.people import NewPerson
from vxl_app.hub.samples import NewSample
from vxl_app.server.app import create_app
from vxl_app.server.hub import answer_hub, create_hub_app
from vxl_app.server.outbox import HUB_OUTBOX, HubOutbox, StationOutbox
from vxl_app.settings import (
    HubAddress,
    HubComputer,
    HubSettings,
    JoinRequest,
    JoinResponse,
    ServerSettings,
    StationComputer,
    StationSettings,
    join_path,
    uplink_path,
)
from vxl_app.station.db import StationDatabase, StationReplicas
from vxl_app.station.service import StationService
from vxlib.domain.machine import MachineSettings
from vxlib.domain.metadata import Operator

from .support import TEMPLATE, call, until_closed

if TYPE_CHECKING:
    from vxl_app.server.stations import StationClient

SCOPE = StationComputer(
    machine=MachineSettings(id="a123456789abcdefghjkmnpqrs"),
    station=StationSettings(name="scope", hub=HubAddress(address="http://hub-host:8000")),
)
HUB_HOST = HubComputer(
    machine=MachineSettings(id="b123456789abcdefghjkmnpqrs"),
    hub=HubSettings(name="Test lab"),
    server=ServerSettings(host=IPv4Address(0)),
)


@pytest.fixture
async def service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AsyncIterator[StationService]:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path / ".voxel"))
    async with StationService(SCOPE, port=0) as running:
        await running.station.create_instrument("bench", TEMPLATE)
        yield running


@dataclass
class _Hub:
    """A hub host: the server of its computer on a window address, with its own hub and no station. Stations reach
    its uplink in memory."""

    app: FastAPI
    records: HubDatabase
    stations: Path
    transport: MemoryTransport
    front: str


@pytest.fixture
async def hub(tmp_path: Path) -> AsyncIterator[_Hub]:
    transport = MemoryTransport()
    records = HubDatabase(tmp_path / "hub-computer" / "hub.sqlite3")
    stations = tmp_path / "hub-computer" / "stations"
    app = create_app(HUB_HOST, hub=records, stations=stations, transport=transport)
    async with Listener(app) as listener:
        yield _Hub(app, records, stations, transport, f"http://127.0.0.1:{listener.port}")


async def _join(front: str, station_id: str, code: str) -> tuple[int, dict[str, str], Any]:
    asked = JoinRequest(code=code, name="scope", host="pc", version=version("vxl-app"))
    return await call(front, "POST", join_path(station_id), asked.model_dump(mode="json"))


async def _until(check: Callable[[], bool], timeout_s: float = 10.0) -> None:
    async with asyncio.timeout(timeout_s):
        for _ in itertools.count():  # the parts give no event for it
            if check():
                return
            await asyncio.sleep(0.05)


async def test_offline_registrations_survive_the_first_hub_sync(tmp_path: Path) -> None:
    person, sample = NewPerson(name="Ana"), NewSample(name="Brain")
    operator = Operator(id="computer:ana", name="Ana")
    with (
        closing(HubDatabase(tmp_path / "hub.sqlite3")) as hub,
        closing(HubReplica(tmp_path / "replica.sqlite3")) as replica,
        closing(StationOutbox(SCOPE.id, hub=replica, outbox=tmp_path / HUB_OUTBOX)) as station,
    ):
        await station.register(person, operator)
        await station.register(sample, operator)
        # The replica takes the Hub's database ID before the sender gets a chance to run.
        await replica.write_page(hub.database_id, "people", [])
        assert [(p.id, p.registration) for p in await station.people()] == [(person.id, "waiting")]
        assert [(s.id, s.registration) for s in await station.samples()] == [(sample.id, "waiting")]

        await station._send_waiting(partial(answer_hub, create_hub_app(hub), station_id=SCOPE.id))
        assert await hub.read(hub.people.get, person.id) is not None
        assert await hub.read(hub.samples.get, sample.id) is not None


async def test_station_directory_during_delivery_and_replication(tmp_path: Path) -> None:
    hub = HubDatabase(tmp_path / "records.sqlite3")
    path = tmp_path / HUB_OUTBOX
    station = StationOutbox(SCOPE.id, hub=hub, outbox=path)
    try:
        for kind in ("samples", "people"):
            request = OperationRequest(
                method="POST",
                target=f"/api/stations/{SCOPE.id}/{kind}",
                headers={"content-type": "application/json"},
                body='{"name":"Ana"}',
            )
            assert (await request.answer(station.app)).status == 202
        station.close()
        station = StationOutbox(SCOPE.id, hub=hub, outbox=path)
        (sample,) = await station.samples()
        assert sample.registration == "waiting"

        sender = HubOutbox(path)
        try:
            add_sample, add_person = sender.waiting()
            key = IDEMPOTENCY_KEY_HEADER.lower()
            sender.answer(add_sample.headers[key], OperationResponse(status=201))
            refusal = OperationResponse(
                status=422, headers={"content-type": "application/problem+json"}, body='{"detail":"Invalid person"}'
            )
            sender.answer(add_person.headers[key], refusal)
        finally:
            sender.close()
        (person,) = await station.people()
        assert (person.registration, person.refusal) == ("refused", "Invalid person")
        assert (await station.samples())[0].registration == "syncing"
        await hub.write(hub.samples.add, NewSample(id=sample.id, name="Renamed"), "tester")
        (synced,) = await station.samples()
        assert (synced.id, synced.name, synced.registration) == (sample.id, "Renamed", "registered")
        await hub.write(hub.samples.archive, sample.id, "tester")
        assert await station.samples() == []
    finally:
        station.close()
        hub.close()


@pytest.mark.slow
async def test_a_station_joins_and_the_hub_runs_its_operations_and_replicates_its_records(
    service: StationService, hub: _Hub, tmp_path: Path
) -> None:
    station_id, front = service.station.info.id, hub.front
    code = await hub.records.write(hub.records.stations.invite, "open-top 1")

    async with asyncio.timeout(30):
        wrong = await _join(front, station_id, "AAAA-AAAA")
        status, _, answer = await _join(front, station_id, code)
        again = await _join(front, station_id, code)
        assert (wrong[0], wrong[2]["errors"][0]["code"]) == (403, "uplink.join_code")
        assert status == 200
        joined = JoinResponse.model_validate(answer)
        assert joined.hub_name == "Test lab"
        assert again[0] == 403  # a code works once

        replica = HubReplica(tmp_path / "station-computer" / "hub-replica.sqlite3")
        here = service.db.path.parent.parent
        own = create_app(
            SCOPE, hub=replica, stations=here, station=service.url, token=joined.token, transport=hub.transport
        )
        async with Listener(own) as own_listener:
            station: StationClient = await hub.app.state.stations.get(station_id)
            await _until(lambda: station.linked and station.online)

            url = f"{front}/api/stations/{station_id}"
            station_lims = f"http://127.0.0.1:{own_listener.port}/api"
            added = await call(url, "POST", "/people", {"name": "Ana"})
            assert added[0] == 202
            ana = added[2]["id"]
            ana_headers = {"Vxl-Operator": ana, "Vxl-Operator-Name": "Ana"}
            opened = await call(url, "POST", "/sessions", {"instrument": "bench"}, ana_headers)
            listed = await call(front, "GET", "/api/stations")
            missing = await call(f"{front}/api/stations/nobody", "GET", "/instruments")

            assert opened[0] == 201
            assert "vxl-feed-cursor" in opened[1]
            (item,) = listed[2]["items"]
            assert (item["id"], item["name"], item["online"]) == (station_id, "scope", True)
            assert item["last_seen_at"] is not None  # the hub saw its uplink
            assert missing[0] == 404

            replica_path = StationReplicas(hub.stations, HUB_HOST.id).path(station_id)

            def replicated() -> list[tuple[str, str]]:
                if not replica_path.exists():
                    return []
                with sqlite3.connect(replica_path) as connection:
                    if not connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'operations'").fetchone():
                        return []  # the hub made the file, and makes its tables next
                    return connection.execute("SELECT operator_id, path FROM operations").fetchall()

            await _until(lambda: (ana, "/sessions") in replicated())
            logs = await call(url, "GET", "/logs?limit=5")
            assert logs[0] == 200  # the hub's replica answers the history routes
            assert logs[2]["table"] == "logs"

            # The outbox takes the person to the hub, 1 time; the hub's records bring them back to the station's
            # replica.
            await _until(lambda: hub.records.people.get(ana) is not None)
            await _until(lambda: replica.people.get(ana) is not None)
            people = (await call(station_lims, "GET", "/people"))[2]  # from the station's replica
            assert [row["name"] for row in people] == ["Ana"]
            through = await call(station_lims, "POST", "/people", {"name": "Ana Lopez"})  # the station passes it on
            assert through[0] == 201
            lopez = through[2]["id"]
            merged = await call(front, "POST", f"/api/people/{ana}:merge", {"into": lopez})
            assert merged[0] == 200
            await _until(lambda: (person := replica.people.get(ana)) is not None and person.merged_into == lopez)
            directory = (await call(url, "GET", "/people"))[2]
            (person,) = [p for p in directory if p["id"] == ana]
            assert (person["merged_into"], person["registration"]) == (lopez, "registered")
            with closing(HubOutbox(here / station_id / HUB_OUTBOX)) as outbox:
                assert outbox.waiting() == []
            assert len(hub.records.people.listed()) == 2

        await _until(lambda: not station.linked)
        offline = await call(f"{front}/api/stations/{station_id}", "GET", "/instruments")
        assert offline[0] == 502
        assert offline[2]["errors"][0]["code"] == "uplink.station_offline"
        assert (await call(url, "GET", "/logs"))[0] == 200

        # The server can reconnect and serve history while the instrument service remains offline.
        service_url = service.url
        await service.__aexit__(None, None, None)
        replica = HubReplica(tmp_path / "station-computer" / "hub-replica.sqlite3")
        restarted = create_app(
            SCOPE, hub=replica, stations=here, station=service_url, token=joined.token, transport=hub.transport
        )
        async with Listener(restarted):
            await _until(lambda: station.linked, timeout_s=3)
            assert not station.online
            await hub.records.write(hub.records.stations.remove, station_id)
            await _until(lambda: not station.linked)
            assert (await call(url, "GET", "/logs"))[0] == 404


@pytest.mark.slow
async def test_hub_windows_get_a_joined_stations_frames_only_while_they_read_them_and_see_its_service_stop(
    service: StationService, tmp_path: Path
) -> None:
    station_id, topic, windows = service.station.info.id, "frames.camera.overview", WebSocketTransport()
    records = HubDatabase(tmp_path / "hub-computer" / "hub.sqlite3")
    app = create_app(HUB_HOST, hub=records, stations=tmp_path / "hub-computer" / "stations")  # on real sockets
    async with Listener(app) as listener, asyncio.timeout(30):
        front = f"http://127.0.0.1:{listener.port}"
        joined = await _join(front, station_id, await records.write(records.stations.invite, "scope"))
        token = JoinResponse.model_validate(joined[2]).token
        settings = SCOPE.model_copy(update={"station": StationSettings(name="scope", hub=HubAddress(address=front))})
        replica = HubReplica(tmp_path / "station-computer" / "hub-replica.sqlite3")
        here = service.db.path.parent.parent
        async with Listener(create_app(settings, hub=replica, stations=here, station=service.url, token=token)):
            station: StationClient = await app.state.stations.get(station_id)
            await _until(lambda: station.linked and station.online)
            feed = f"{front}/api/stations/{station_id}/feed"
            service._publisher.publish_frame(topic, b"old", None)
            window = await windows.connect(f"{feed}/frames")
            shown: list[bytes] = []
            while b"old" not in shown:  # the station sends its frames once a window reads them
                message = FrameMessage.from_wire(await window.receive())
                shown = [value.frame for value in message.topics.values() if value is not None]
            await window.close()
            await _until(lambda: not station.feeds.frames.has_sources)  # the station stopped sending them
            service._publisher.remove_frames([topic])
            window = await windows.connect(f"{feed}/frames")
            next_window = FrameMessage.from_wire(await window.receive())
            await window.close()

            state = await windows.connect(f"{feed}/state")
            await state.receive()
            await service.__aexit__(None, None, None)  # the service stops, and its server stays
            closed = await until_closed(state)
            listed = await call(front, "GET", "/api/stations")

    assert next_window.topics == {}  # no old frame
    assert closed.code == FEED_CLOSED
    assert [(item["id"], item["online"]) for item in listed[2]["items"]] == [(station_id, False)]


@pytest.mark.slow
async def test_a_station_with_an_unknown_token_is_refused(service: StationService, hub: _Hub) -> None:
    station_id = service.station.info.id
    async with asyncio.timeout(10):
        made_up = "made-up"
        with pytest.raises(ConnectionRefusedError, match="401"):
            await hub.transport.connect(f"memory:{uplink_path(station_id, 'control')}", token=made_up)
        with pytest.raises(ConnectionRefusedError, match="401"):  # no token, from another computer
            await hub.transport.connect(f"memory:{uplink_path(station_id, 'control')}")
    assert await hub.app.state.stations.find(station_id) is None


async def test_the_hub_reads_the_station_of_its_computer_in_place_and_never_writes_it(tmp_path: Path) -> None:
    local = "c123456789abcdefghjkmnpqrs"
    db = StationDatabase(tmp_path / local / "records.sqlite3")
    replicas = StationReplicas(tmp_path, local)

    cursors = await replicas.cursors(local)  # the hub never replicates it: there is nothing to catch up
    with pytest.raises(ValueError, match="never writes"):
        await replicas.write_page(local, db.database_id, "logs", [])
    db.close()

    assert cursors is None


@pytest.mark.slow
async def test_a_hub_shows_the_station_of_its_computer_which_never_uplinks_and_takes_its_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path / ".voxel"))
    settings = SCOPE.model_copy(update={"station": StationSettings(name="scope", hub=HubSettings(name="Small lab"))})
    transport = MemoryTransport()
    hub = HubDatabase(tmp_path / ".voxel" / "hub" / "records.sqlite3")
    async with StationService(settings, port=0) as service:
        stations = service.db.path.parent.parent
        app = create_app(settings, hub=hub, stations=stations, station=service.url, transport=transport)
        async with Listener(app) as listener, asyncio.timeout(20):
            front = f"http://127.0.0.1:{listener.port}"
            await _until(lambda: service.station.info.name == "scope")
            listed = await call(front, "GET", "/api/stations")
            with pytest.raises(ConnectionRefusedError, match="401"):  # it has no token: it is reached directly
                await transport.connect(f"memory:{uplink_path(SCOPE.id, 'control')}")
            added = await call(f"{front}/api/stations/{SCOPE.id}", "POST", "/people", {"name": "Ana"})
            ana = added[2]["id"]
            await _until(lambda: hub.people.get(ana) is not None)  # its outbox goes to the hub in place
            local = [station.id for station in await hub.read(hub.stations.listed)]

    assert [item["id"] for item in listed[2]["items"]] == [SCOPE.id]
    assert local == [SCOPE.id]
    assert added[0] == 202
