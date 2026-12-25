"""Tests for the station as feed topics: what goes out when the station changes."""

import asyncio
import datetime as dt
import logging
from collections.abc import AsyncIterator
from pathlib import Path, PurePosixPath
from uuid import uuid4

import pytest
from vxl_app.api.feed import FeedPublisher
from vxl_app.settings import HubSettings, StationComputer, StationSettings
from vxl_app.station.service import StationService
from vxlib.domain.machine import MachineSettings
from vxlib.domain.metadata import MetadataSchemaChoice, Operator
from vxlib.imaging import Transform
from vxlib.vector import Vec3D

from vxl.acquisition import Acquisition, Image, Visit
from vxl.live import LiveLayer, LiveStreamEnded

from .support import TEMPLATE

SCOPE = StationComputer(
    machine=MachineSettings(id="a123456789abcdefghjkmnpqrs"), station=StationSettings(name="scope", hub=HubSettings())
)

P = f"stations.{SCOPE.id}"

_TRANSFORM = Transform(
    Vec3D(z=0.0, y=0.0, x=0.0),
    (Vec3D(z=1.0, y=0.0, x=0.0), Vec3D(z=0.0, y=1.0, x=0.0), Vec3D(z=0.0, y=0.0, x=1.0)),
    (2, 4, 4),
)


@pytest.fixture
async def service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AsyncIterator[StationService]:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path / ".voxel"))
    async with StationService(SCOPE, port=0) as running:
        yield running


def _feed(service: StationService) -> FeedPublisher:
    return service._publisher


def _acquisition(created_at: dt.datetime, visits: list[Visit] | None = None) -> Acquisition:
    return Acquisition(
        id=uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
        host="rig",
        created_at=created_at,
        folder=PurePosixPath(f"runs/{uuid4().hex}"),
        instrument_config={"id": "bench"},
        instrument_state={"metadata_schema": MetadataSchemaChoice.imaging().model_dump(mode="json")},
        visits=visits or [Visit(task="a", profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}})],
    )


async def test_a_change_publishes_only_the_topics_that_changed(service: StationService) -> None:
    station = service.station
    await station.create_instrument("bench", TEMPLATE)
    await station.open_session("bench")
    feed = _feed(service)

    async with feed.state.connect() as connection:
        first = await anext(connection)
        session = station.session
        assert session is not None
        async with session.lend() as instrument:
            await instrument.set_device_properties("camera", {"exposure_time_ms": 12.5})
        changed = await anext(connection)
        kept, view = feed.state.snapshot(), station.view.value

    assert first.full
    assert f"{P}.session.instrument.devices.camera.props.exposure_time_ms" in changed.topics
    assert f"{P}.session.instrument.devices.camera.interface" not in changed.topics
    assert f"{P}.session.instrument.config" not in changed.topics
    assert first.merge(changed) == kept
    shown = {topic: value for topic, value in kept.topics.items() if not topic.startswith((f"{P}.log",))}
    assert shown == {f"{P}.{topic}": view.model_dump_topic(topic) for topic in view.model_topics()}


async def test_frames_go_out_under_their_camera_and_layer_while_a_session_is_active_until_their_stream_ends(
    service: StationService,
) -> None:
    station = service.station
    live = station._live
    feed = _feed(service)
    await station.create_instrument("bench", TEMPLATE)

    async with feed.frames.connect() as frames:
        await live.emit(("camera", LiveLayer.OVERVIEW, b"no session", None))
        await station.open_session("bench")
        await live.emit(("camera", LiveLayer.OVERVIEW, b"frame", None))
        message = await anext(frames)
        await live.emit(LiveStreamEnded(camera="camera"))
        removed = await anext(frames)

    assert {topic: value and value.frame for topic, value in message.topics.items()} == {
        f"{P}.frames.camera.overview": b"frame"
    }
    assert removed.topics == {f"{P}.frames.camera.overview": None}


async def test_a_saved_acquisition_publishes_only_the_facts_and_reports_that_changed(service: StationService) -> None:
    visits = [
        Visit(task=task, profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}}) for task in "ab"
    ]
    acquisition = _acquisition(dt.datetime.now(tz=dt.UTC), visits)
    written = Image(transform=_TRANSFORM, frames_collected=1)
    progress = [visits[0], visits[1].model_copy(update={"channels": {"main": {"camera": written}}})]

    async with _feed(service).state.connect() as connection:
        await anext(connection)
        await service.recorder.save(acquisition, write_file=False)
        created = await anext(connection)
        await service.recorder.save(
            acquisition.model_copy(update={"revision": 2, "visits": progress}), write_file=False
        )
        changed = await anext(connection)

    assert created.topics[f"{P}.acquisition.id"] == str(acquisition.id)
    assert created.topics[f"{P}.acquisition_report.status"] == "preparing"
    assert {f"{P}.acquisition.visits.0.task", f"{P}.acquisition.visits.1.task"} <= created.topics.keys()
    assert changed.cursor.seq == created.cursor.seq + 1
    assert changed.topics.keys() == {
        f"{P}.acquisition.revision",
        f"{P}.acquisition.visits.1.channels.main",
        f"{P}.acquisition_report.visits.1.progress",
    }


async def test_the_newest_stored_acquisition_is_shown_and_an_older_save_does_not_replace_it(
    service: StationService,
) -> None:
    now = dt.datetime.now(tz=dt.UTC)
    older, newer = _acquisition(now - dt.timedelta(hours=2)), _acquisition(now - dt.timedelta(hours=1))

    for acquisition in (newer, older, older.ended("interrupted", now, [])):
        await service.recorder.save(acquisition, write_file=False)

    assert _feed(service).state.snapshot().topics[f"{P}.acquisition.id"] == str(newer.id)


async def test_the_newest_log_line_is_a_topic(service: StationService) -> None:

    logging.getLogger("vxl_app.test_station").warning("kept")
    await service.journal.mark()  # wait until the line is stored
    await asyncio.sleep(0)  # and published on the loop
    newest = (await service.db.read(service.db.logs.newest, 1))[-1]

    assert _feed(service).state.snapshot().topics[f"{P}.log"] == newest.model_dump(mode="json")


async def test_a_reader_sees_the_station_close_before_the_feed_ends(service: StationService) -> None:
    async with _feed(service).state.connect() as connection:
        await service.__aexit__(None, None, None)
        async with asyncio.timeout(1):
            seen = [message async for message in connection]

    assert seen[-1].topics[f"{P}.status"] == "closed"
