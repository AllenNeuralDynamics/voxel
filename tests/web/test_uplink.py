"""The uplink: a station's server dials the lab's server, joins with a code, and the lab passes operations on, reads
the station's feed and copies its records."""

import asyncio
import itertools
import sqlite3
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from importlib.metadata import version
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import pytest

from vxl.lab import LabRecords, LabRecordsCopy, StationCopies
from vxl.settings import LabSettings, ServerSettings, StationSettings, VoxelSettings
from vxl.station.records import StationRecords
from vxl.web.lab import LAB_OUTBOX, LabOutbox
from vxl.web.listener import Listener
from vxl.web.server import Server
from vxl.web.station import StationService
from vxl.web.transport import MemoryTransport
from vxl.web.uplink import JoinRequest, JoinResponse, UplinkUpstream, join_path

from .support import TEMPLATE, call

SCOPE = VoxelSettings(
    id="a123456789abcdefghjkmnpqrs", lab="http://lab-host:8000", station=StationSettings(name="scope")
)
LAB_HOST = VoxelSettings(
    id="b123456789abcdefghjkmnpqrs", lab=LabSettings(name="Test lab"), server=ServerSettings(host=IPv4Address(0))
)


@pytest.fixture
async def service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AsyncIterator[StationService]:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path / ".voxel"))
    async with StationService(SCOPE, port=0) as running:
        await running.station.create_instrument("bench", TEMPLATE)
        yield running


@dataclass
class _Lab:
    """A lab host: the server of its computer on a window address, with its own lab and no station. Stations reach
    its uplink in memory."""

    server: Server
    records: LabRecords
    stations: Path
    transport: MemoryTransport
    front: str


@pytest.fixture
async def lab(tmp_path: Path) -> AsyncIterator[_Lab]:
    transport = MemoryTransport()
    records = LabRecords(tmp_path / "lab-computer" / "lab.sqlite3")
    stations = tmp_path / "lab-computer" / "stations"
    server = Server(LAB_HOST, lab=records, stations=stations, transport=transport)
    async with server, Listener(server.app) as listener:
        yield _Lab(server, records, stations, transport, f"http://127.0.0.1:{listener.port}")


async def _join(front: str, station_id: str, code: str) -> tuple[int, dict[str, str], Any]:
    asked = JoinRequest(code=code, name="scope", host="pc", version=version("vxl"))
    return await call(front, "POST", join_path(station_id), asked.model_dump(mode="json"))


async def _until(check: Callable[[], bool], timeout_s: float = 10.0) -> None:
    async with asyncio.timeout(timeout_s):
        for _ in itertools.count():  # the parts give no event for it
            if check():
                return
            await asyncio.sleep(0.05)


@pytest.mark.slow
async def test_a_station_joins_and_the_lab_runs_its_operations_and_copies_its_records(
    service: StationService, lab: _Lab, tmp_path: Path
) -> None:
    station_id, front = service.station.info.id, lab.front
    code = lab.records.stations.invite("open-top 1")

    async with asyncio.timeout(30):
        wrong = await _join(front, station_id, "AAAA-AAAA")
        status, _, answer = await _join(front, station_id, code)
        again = await _join(front, station_id, code)
        assert (wrong[0], wrong[2]["errors"][0]["code"]) == (403, "uplink.join_code")
        assert status == 200
        joined = JoinResponse.model_validate(answer)
        assert joined.lab_name == "Test lab"
        assert again[0] == 403  # a code works once

        copy = LabRecordsCopy(tmp_path / "station-computer" / "lab-copy.sqlite3")
        here = service.station.records.path.parent.parent
        own = Server(SCOPE, lab=copy, stations=here, station=service.url, token=joined.token, transport=lab.transport)
        async with own:
            station = lab.server.station(station_id)
            assert isinstance(station, UplinkUpstream)
            await _until(lambda: station.linked and not station.relay.closed)

            url = f"{front}/api/stations/{station_id}"
            added = await call(url, "POST", "/people", {"name": "Ana"})  # added at the station, offline or not
            assert (added[0], added[2]["pending"]) == (202, True)
            ana = added[2]["id"]
            ana_headers = {"Vxl-Operator": ana, "Vxl-Operator-Name": "Ana"}
            opened = await call(url, "POST", "/session:open", {"instrument": "bench"}, ana_headers)
            listed = await call(front, "GET", "/api/stations")
            missing = await call(f"{front}/api/stations/nobody", "GET", "/instruments")

            assert opened[0] == 200
            assert "vxl-feed-cursor" in opened[1]
            assert listed[2]["items"] == [{"id": station_id, "name": "scope", "online": True}]
            assert missing[0] == 404

            service.station.records.operations.flush()
            copied_to = StationCopies(lab.stations, LAB_HOST.id).path(station_id)

            def copied() -> list[tuple[str, str]]:
                if not copied_to.exists():
                    return []
                with sqlite3.connect(copied_to) as connection:
                    return connection.execute("SELECT operator_id, path FROM operations").fetchall()

            await _until(lambda: (ana, "/session:open") in copied())
            logs = await call(url, "GET", "/logs?limit=5")
            assert logs[0] == 200  # the lab's copy answers the history routes
            assert logs[2]["table"] == "logs"

            # The outbox takes the person to the lab, 1 time; the lab's records bring them back to the station's copy.
            await _until(lambda: lab.records.people.get(ana) is not None)
            await _until(lambda: copy.people.get(ana) is not None)
            people = (await call(url, "GET", "/people"))[2]
            assert [(row["name"], row["pending"]) for row in people] == [("Ana", False)]
            lopez = (await call(front, "POST", "/api/lab/people", {"name": "Ana Lopez"}))[2]["id"]
            merged = await call(front, "POST", f"/api/lab/people/{ana}:merge", {"into": lopez})
            assert merged[0] == 200
            await _until(lambda: (person := copy.people.get(ana)) is not None and person.merged_into == lopez)
            assert LabOutbox(here / station_id / LAB_OUTBOX).waiting() == []
            assert len(lab.records.people.listed()) == 2

        await _until(lambda: not station.linked)
        offline = await call(f"{front}/api/stations/{station_id}", "GET", "/instruments")
        assert offline[0] == 502
        assert offline[2]["errors"][0]["code"] == "uplink.station_offline"


@pytest.mark.slow
async def test_a_station_with_an_unknown_token_is_refused(service: StationService, lab: _Lab) -> None:
    station_id = service.station.info.id
    async with asyncio.timeout(10):
        made_up = "made-up"
        with pytest.raises(ConnectionRefusedError, match="401"):
            await lab.transport.connect(f"memory:/api/stations/{station_id}/uplink/control", token=made_up)
        with pytest.raises(ConnectionRefusedError, match="401"):  # no token, from another computer
            await lab.transport.connect(f"memory:/api/stations/{station_id}/uplink/control")
    station = lab.server.station(station_id)
    assert isinstance(station, UplinkUpstream)
    assert not station.linked


def test_the_lab_reads_the_station_of_its_computer_in_place_and_never_writes_it(tmp_path: Path) -> None:
    local = "c123456789abcdefghjkmnpqrs"
    records = StationRecords(tmp_path / local / "records.sqlite3", resolve_root=lambda _: tmp_path)
    copies = StationCopies(tmp_path, local)

    cursors = copies.cursors(local)  # the lab never copies it: there is nothing to catch up
    with pytest.raises(ValueError, match="never writes"):
        copies.write(local, records.database_id, "logs", [])

    assert cursors is None


@pytest.mark.slow
async def test_a_lab_shows_the_station_of_its_computer_which_never_uplinks_and_takes_its_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path / ".voxel"))
    settings = SCOPE.model_copy(update={"lab": LabSettings(name="Small lab")})
    transport = MemoryTransport()
    lab = LabRecords(tmp_path / ".voxel" / "lab" / "records.sqlite3")
    async with StationService(settings, port=0) as service:
        stations = service.station.records.path.parent.parent
        server = Server(settings, lab=lab, stations=stations, station=service.url, transport=transport)
        async with server, Listener(server.app) as listener, asyncio.timeout(20):
            front = f"http://127.0.0.1:{listener.port}"
            await _until(lambda: service.station.info.name == "scope")
            listed = await call(front, "GET", "/api/stations")
            with pytest.raises(ConnectionRefusedError, match="401"):  # it has no token: it is reached directly
                await transport.connect(f"memory:/api/stations/{SCOPE.id}/uplink/control")
            added = await call(f"{front}/api/stations/{SCOPE.id}", "POST", "/people", {"name": "Ana"})
            await _until(lambda: lab.people.get(added[2]["id"]) is not None)  # its outbox goes to the lab in place

    assert [item["id"] for item in listed[2]["items"]] == [SCOPE.id]
    assert [station.id for station in lab.stations.listed()] == [SCOPE.id]
    assert added[0] == 202
