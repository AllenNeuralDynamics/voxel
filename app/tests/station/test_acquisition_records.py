import asyncio
import datetime as dt
import json
import logging
import sqlite3
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, closing
from pathlib import Path, PurePosixPath

import pytest
from pydantic import ValidationError
from vxl_app.api.operations import interrupt_open
from vxl_app.hub.db import HubDatabase
from vxl_app.hub.samples import NewSample, SampleQuery
from vxl_app.server.history import StationHistory
from vxl_app.server.stations import index_acquisitions
from vxl_app.station.acquisitions import ACQUISITION_FILE, LOG_FILE, RECORD_FOLDER, StationAcquisitionRecorder
from vxl_app.station.db import StationDatabase
from vxl_app.station.logs import LogJournal
from vxlib.domain.metadata import MetadataSchemaChoice, Operator
from vxlib.imaging import FrameRange, Transform
from vxlib.issues import Failure, RejectedError
from vxlib.schema import new_id
from vxlib.vector import Vec3D

from vxl.acquisition import Acquisition, Image, Visit, VisitRecording
from vxl.errors import CaptureError
from vxl.storage import LocalLocation, LocationRole

_SCHEMA = MetadataSchemaChoice.imaging().model_dump(mode="json")
_TRANSFORM = Transform(
    Vec3D(z=0.0, y=0.0, x=0.0),
    (Vec3D(z=2.0, y=0.0, x=0.0), Vec3D(z=0.0, y=0.5, x=0.0), Vec3D(z=0.0, y=0.0, x=0.5)),
    (10, 64, 64),
)
_LOCATION = LocalLocation(role=LocationRole.DESTINATION, host="rig", path="/data/runs/1/camera.ome.zarr")


def _acquisition(visits: int = 1) -> Acquisition:
    visit = Visit(task="brain", profile="gfp", channels={"gfp": {"camera": Image(transform=_TRANSFORM)}})
    return Acquisition(
        id=uuid.uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
        host="rig",
        created_at=dt.datetime.now(tz=dt.UTC),
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": "exaspim-1"},
        instrument_state={
            "metadata_schema": _SCHEMA,
            "plan": [{"id": "brain", "metadata": {"notes": "left hemisphere"}}],
        },
        visits=[visit] * visits,
    )


def test_acquisition_requires_the_frozen_procedure_schema() -> None:
    record = _acquisition().model_dump(mode="json")
    state = record["instrument_state"]
    del state["metadata_schema"]
    with pytest.raises(ValidationError, match="metadata_schema"):
        Acquisition.model_validate(record)
    state["metadata_schema"] = {"type_id": _SCHEMA["type_id"], "version": 1}
    with pytest.raises(ValidationError, match="body"):
        Acquisition.model_validate(record)


async def _capture(visit: VisitRecording, frames: int, *, folder: str = "runs/1") -> None:
    await visit.image_opened(
        "camera", _LOCATION.model_copy(update={"path": f"/data/{folder}/{visit.index}/camera.ome.zarr"})
    )
    await visit.frames("camera", frames)


async def _fail(error: BaseException) -> None:
    raise error


STATION_ID = "a123456789abcdefghjkmnpqrs"


@asynccontextmanager
async def _recorder(tmp_path: Path, root: Path | None = None) -> AsyncGenerator[StationAcquisitionRecorder]:
    with closing(StationDatabase(tmp_path / "records.sqlite3")) as db:
        recorder = StationAcquisitionRecorder(
            db, LogJournal(db.logs), resolve_root=lambda _spec: root or tmp_path / "data"
        )
        await recorder.initialize()
        yield recorder


@pytest.fixture
async def recorder(tmp_path: Path) -> AsyncGenerator[StationAcquisitionRecorder]:
    async with _recorder(tmp_path) as opened:
        yield opened


def _file(tmp_path: Path, name: str = ACQUISITION_FILE) -> str:
    return (tmp_path / "data" / "runs/1" / RECORD_FOLDER / name).read_text(encoding="utf-8")


async def test_acquisition_portable_record_preserves_each_visit(
    recorder: StationAcquisitionRecorder, tmp_path: Path
) -> None:
    acquisition = _acquisition(3)

    async def run_all() -> None:
        async with recorder.record(acquisition) as run:
            for index in range(3):
                async with run.visit(index) as visit:
                    await _capture(visit, 10 if index == 0 else 4)

    with pytest.raises(CaptureError):
        await run_all()

    stored = await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)
    assert stored.status == "failed"
    assert [visit.status for visit in stored.visits] == ["completed", "failed", "skipped"]
    assert [visit.image_status("camera") for visit in stored.visits] == ["completed", "partial", "skipped"]
    assert ([failure.code for failure in stored.visits[1].failures], stored.failures) == (
        ["acquisition.frames_missing"],
        [],
    )
    assert Acquisition.model_validate_json(stored.model_dump_json(by_alias=True)) == stored

    text = _file(tmp_path)
    written = json.loads(text)
    assert len(written["roots"]) == 1
    assert (written["schema"], written["revision"], written["result"]) == (
        "voxel.acquisition/1",
        stored.revision,
        "failed",
    )
    assert Acquisition.model_validate_json(text) == stored


async def test_capture_and_cleanup_errors_are_both_kept(recorder: StationAcquisitionRecorder) -> None:
    acquisition = _acquisition()
    group = ExceptionGroup("visit 0", [TimeoutError("grab timed out"), RuntimeError("stack did not close")])
    with pytest.raises(ExceptionGroup):
        async with recorder.record(acquisition) as run, run.visit(0):
            await _fail(group)
    stored = await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)
    (failure,) = stored.visits[0].failures  # a group is 1 error, with each of its errors in the cause
    assert (failure.msg, failure.cause[0].message) == (
        "Volume 0 failed.",
        "visit 0: TimeoutError: grab timed out | RuntimeError: stack did not close",
    )


async def test_a_failure_before_the_stacks_open_fails_the_visit(recorder: StationAcquisitionRecorder) -> None:
    acquisition = _acquisition()
    stage = Failure(code="acquisition.stage", msg="the stage did not stop", loc=("x_axis",))
    with pytest.raises(CaptureError):
        async with recorder.record(acquisition) as run, run.visit(0):
            await _fail(CaptureError(stage))
    stored = await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)
    assert (stored.visits[0].status, stored.visits[0].image_status("camera")) == ("failed", "failed")
    assert stored.visits[0].failures == [stage]


async def test_a_cancel_cancels_and_a_second_cancel_does_not_stop_the_ending_save(
    recorder: StationAcquisitionRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    acquisition = _acquisition(2)
    visiting, ending, second_cancel, ended = asyncio.Event(), asyncio.Event(), asyncio.Event(), asyncio.Event()
    save = recorder.save

    async def held_at_the_end(value: Acquisition, *, write_file: bool = True) -> None:
        if value.result is None:
            return await save(value, write_file=write_file)
        ending.set()
        try:
            await second_cancel.wait()
            await save(value, write_file=write_file)
        finally:
            ended.set()

    async def body() -> None:
        async with recorder.record(acquisition) as run, run.visit(0):
            visiting.set()
            await asyncio.sleep(10)

    monkeypatch.setattr(recorder, "save", held_at_the_end)
    task = asyncio.create_task(body())
    await visiting.wait()
    task.cancel()
    await ending.wait()
    task.cancel()
    second_cancel.set()
    await asyncio.gather(task, return_exceptions=True)
    await ended.wait()  # the 2nd cancel ends the task, and the ending save goes on without it

    stored = await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)
    assert stored.status == "cancelled"
    assert [visit.status for visit in stored.visits] == ["cancelled", "skipped"]


@pytest.mark.parametrize("revision", [1, 2], ids=["after-the-first-save", "after-the-start-save"])
async def test_a_cancel_while_the_acquisition_starts_ends_it_cancelled(
    recorder: StationAcquisitionRecorder,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    revision: int,
) -> None:
    acquisition = _acquisition(2)
    saved = asyncio.Event()
    save = recorder.save

    async def stopped_after_a_save(value: Acquisition, *, write_file: bool = True) -> None:
        await save(value, write_file=write_file)
        if value.revision == revision:
            saved.set()
            await asyncio.sleep(10)  # the station is still starting the acquisition when the cancel comes

    async def body() -> None:
        async with recorder.record(acquisition) as run, run.visit(0):
            pass

    monkeypatch.setattr(recorder, "save", stopped_after_a_save)
    task = asyncio.create_task(body())
    await saved.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    stored = await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)
    assert stored.status == "cancelled"
    assert [visit.status for visit in stored.visits] == ["skipped", "skipped"]
    assert (tmp_path / "data" / "runs/1" / RECORD_FOLDER / LOG_FILE).is_file()  # the log window closed and was written
    assert "could not be saved" not in caplog.text


async def test_a_failed_ending_save_keeps_the_real_error_and_the_next_start_interrupts(
    recorder: StationAcquisitionRecorder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acquisition = _acquisition()
    save = recorder.save

    async def full_disk(value: Acquisition, *, write_file: bool = True) -> None:
        if value.result is not None:
            raise OSError("disk full")
        return await save(value, write_file=write_file)

    monkeypatch.setattr(recorder, "save", full_disk)
    with pytest.raises(TimeoutError, match="the real error"):
        async with recorder.record(acquisition):
            await _fail(TimeoutError("the real error"))
    monkeypatch.undo()

    async with _recorder(tmp_path) as later:
        stored = await later.db.read(later.db.acquisitions.get, acquisition.id)
    assert (stored.status, stored.visits[0].status) == ("interrupted", "skipped")
    assert [failure.code for failure in stored.failures] == ["acquisition.interrupted"]


async def test_the_run_cannot_change_after_its_block(recorder: StationAcquisitionRecorder) -> None:
    async with recorder.record(_acquisition()) as run, run.visit(0) as visit:
        await _capture(visit, 10)
    with pytest.raises(RuntimeError, match="has ended"):
        async with run.visit(0):
            pass


async def test_an_image_is_writing_until_it_closes_and_failed_when_its_visit_ends_without_a_close(
    recorder: StationAcquisitionRecorder, tmp_path: Path
) -> None:
    acquisition = _acquisition(visits=2)
    async with recorder.record(acquisition) as run:
        async with run.visit(0) as visit:
            await _capture(visit, 10)
            before = run.value.visits[0].location_status("camera")
            await visit.image_closed("camera")
        async with run.visit(1) as visit:
            await _capture(visit, 10)

    stored = await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)
    assert before == "writing"
    assert [visit.location_status("camera") for visit in stored.visits] == ["available", "failed"]
    assert [visit.image_status("camera") for visit in stored.visits] == ["completed", "completed"]
    assert Acquisition.model_validate_json(_file(tmp_path)) == stored


async def test_after_a_crash_the_open_visit_is_interrupted_and_its_image_is_not_known_to_be_complete(
    recorder: StationAcquisitionRecorder, tmp_path: Path
) -> None:
    acquisition = _acquisition(visits=2)
    run = recorder.record(acquisition)
    recording = await run.__aenter__()  # the station dies inside the visit: no block ever ends
    open_visit = recording.visit(0)  # kept, so it is not closed when it is collected
    visit = await open_visit.__aenter__()
    await _capture(visit, 6)

    async with _recorder(tmp_path) as later:
        stored = await later.db.read(later.db.acquisitions.get, acquisition.id)
    assert [v.status for v in stored.visits] == ["interrupted", "skipped"]
    ended = stored.visits[0]
    assert (ended.image_status("camera"), ended.location_status("camera")) == ("partial", "failed")


async def test_progress_is_saved_without_a_file_write_and_an_older_snapshot_is_ignored(
    recorder: StationAcquisitionRecorder, tmp_path: Path
) -> None:
    acquisition = _acquisition()
    seen: list[int] = []
    recorder.newest_acquisition.subscribe(lambda value: None if value is None else seen.append(value.revision))
    async with recorder.record(acquisition) as run, run.visit(0) as visit:
        await visit.image_opened(
            "camera", _LOCATION.model_copy(update={"path": f"/data/runs/1/{visit.index}/camera.ome.zarr"})
        )
        file_revision = json.loads(_file(tmp_path))["revision"]
        await visit.frames("camera", 5)
        assert json.loads(_file(tmp_path))["revision"] == file_revision  # saved, but no file write
        assert (await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)).visits[0].progress == (5, 10)
        await visit.frames("camera", 10)
        older = run.value.model_copy(update={"revision": 2})
    assert seen == sorted(seen)
    assert not await recorder.db.write(recorder.db.acquisitions.save, older)


async def test_a_file_that_cannot_be_written_does_not_stop_the_acquisition(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where a folder should be", encoding="utf-8")
    acquisition = _acquisition()
    async with _recorder(tmp_path, blocked) as recorder:
        async with recorder.record(acquisition) as run, run.visit(0) as visit:
            await _capture(visit, 10)
        assert (await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)).status == "completed"
    assert "could not be written" in caplog.text


async def test_the_log_window_follows_the_acquisition_and_its_end_writes_its_log(
    recorder: StationAcquisitionRecorder, tmp_path: Path
) -> None:
    log = logging.getLogger("vxl_app.test_records")
    log.setLevel(logging.INFO)
    acquisition = _acquisition()
    async with recorder.journal.capture():
        log.info("before")
        async with recorder.record(acquisition) as run, run.visit(0) as visit:
            log.info("during")
            await _capture(visit, 10)
        log.info("after")
    messages = [json.loads(line)["message"] for line in _file(tmp_path, LOG_FILE).splitlines()]
    assert "during" in messages
    assert "before" not in messages
    assert "after" not in messages


async def test_dropped_frames_leave_gaps_and_only_unaccounted_frames_fail_a_visit(
    recorder: StationAcquisitionRecorder,
) -> None:
    acquisition = _acquisition(2)

    async def run_all() -> None:
        async with recorder.record(acquisition) as run:
            async with run.visit(0) as visit:
                await _capture(visit, 6)
                await visit.frames_dropped("camera", [FrameRange(first=6, last=9)])
            async with run.visit(1) as visit:
                await _capture(visit, 6)
                await visit.frames_dropped("camera", [FrameRange(first=6, last=7)])

    with pytest.raises(CaptureError):
        await run_all()

    stored = await recorder.db.read(recorder.db.acquisitions.get, acquisition.id)
    assert [visit.status for visit in stored.visits] == ["completed", "failed"]
    assert [visit.image_status("camera") for visit in stored.visits] == ["gaps", "partial"]
    assert stored.visits[1].missing() == {"camera": 2}


async def test_each_save_of_a_run_moves_its_change_on_so_a_replica_can_ask_for_what_changed(
    recorder: StationAcquisitionRecorder,
) -> None:
    acquisition = _acquisition()
    changes: list[int] = []
    database = sqlite3.connect(recorder.db.path)
    async with recorder.record(acquisition) as run, run.visit(0) as visit:
        changes.append(database.execute("SELECT change_seq FROM acquisitions").fetchone()[0])
        await _capture(visit, 10)
    changes.append(database.execute("SELECT change_seq FROM acquisitions").fetchone()[0])
    database.close()

    assert 0 < changes[0] < changes[1]


async def test_a_task_incomplete_between_visits_keeps_its_stop_reason(recorder: StationAcquisitionRecorder) -> None:
    async with recorder.record(_acquisition(2)) as run:
        async with run.visit(0) as visit:
            await _capture(visit, 10)
        partial = run.value
        assert partial.tasks()[0].status == "running"
        at = dt.datetime.now(tz=dt.UTC)
        (cancelled,) = partial.ended("cancelled", at).tasks()
        (interrupted,) = partial.ended("interrupted", at).tasks()
        assert (cancelled.status, cancelled.ended_at) == ("cancelled", at)
        assert (interrupted.status, interrupted.ended_at) == ("interrupted", None)
    assert run.value.result == "failed"
    assert run.value.tasks()[0].status == "failed"


def test_task_outcomes_follow_interleaved_visits_and_preserve_the_plan() -> None:
    run = _acquisition()
    at = run.created_at
    visit = run.visits[0]
    completed = visit.model_copy(update={"started_at": at, "ended_at": at, "result": "completed"})
    run = run.changed(
        instrument_state={"metadata_schema": _SCHEMA, "plan": [{"id": "brain"}, {"id": "other"}, {"id": "later"}]},
        visits=[completed, completed.model_copy(update={"task": "other"}), visit],
    )
    assert [t.status for t in run.tasks()] == ["running", "completed", "pending"]
    ended = run.ended("interrupted", at)
    assert [(t.id, t.visits, t.status) for t in ended.tasks()] == [
        ("brain", (0, 2), "interrupted"),
        ("other", (1,), "completed"),
        ("later", (), "skipped"),
    ]
    assert {"tasks", "report"}.isdisjoint(ended.model_dump())


async def test_two_stations_cannot_claim_one_acquisition(tmp_path: Path) -> None:
    run = _acquisition()
    with closing(HubDatabase(tmp_path / "hub.sqlite3")) as hub:
        await hub.write(hub.acquisitions.index, STATION_ID, "first", [(1, run)])
        with pytest.raises(RejectedError, match="same acquisition"):
            await hub.write(hub.acquisitions.index, new_id(), "second", [(1, run)])
        assert await hub.read(hub.acquisitions.station, str(run.id)) == STATION_ID
        assert await hub.read(hub.acquisitions.cursor, "second") == 0


async def test_a_sample_registered_after_imaging_links_once(
    recorder: StationAcquisitionRecorder, tmp_path: Path
) -> None:
    sample = NewSample(name="Brain")
    plan = [{"id": "brain", "sample": {"id": sample.id, "name": sample.name}, "metadata": {"side": "left"}}]
    async with (
        recorder.record(_acquisition().changed(instrument_state={"metadata_schema": _SCHEMA, "plan": plan})) as run,
        run.visit(0) as visit,
    ):
        await _capture(visit, 10)

    history = StationHistory(recorder.db.path)
    hub = HubDatabase(tmp_path / "hub.sqlite3")
    try:
        await index_acquisitions(hub, STATION_ID, history, (await history.cursors())["acquisitions"])
        (before,) = await hub.read(hub.procedures.listed)
        assert before.inputs == []
        await hub.write(hub.samples.add, NewSample(name=sample.name), STATION_ID)
        await hub.write(hub.samples.add, sample, STATION_ID)
        await index_acquisitions(hub, STATION_ID, history, (await history.cursors())["acquisitions"])
        (after,) = await hub.read(hub.procedures.listed)
        assert (after.id, after.status, after.inputs) == (before.id, "completed", [sample.id])
        (row,) = (await hub.read(hub.samples.search, SampleQuery(has_runs=True))).items
        assert (row.id, row.procedure_count, row.run_count) == (sample.id, 1, 1)
        assert await history.task_metadata(str(run.value.id), "brain") == {"side": "left"}
    finally:
        history.close()
        hub.close()


async def test_sample_history_counts_started_tasks_and_distinct_runs_in_a_failed_acquisition(
    recorder: StationAcquisitionRecorder, tmp_path: Path
) -> None:
    with closing(HubDatabase(tmp_path / "hub.sqlite3")) as hub, closing(StationHistory(recorder.db.path)) as history:
        a, b, c = [await hub.write(hub.samples.add, NewSample(name=name), STATION_ID) for name in ("A", "B", "C")]
        plan = [
            {"id": task, "sample": {"id": sample.id, "name": sample.name}}
            for task, sample in [("left", a), ("right", a), ("other", b), ("skipped", c)]
        ]
        recording = _acquisition()
        visit = recording.visits[0]
        visits = [visit.model_copy(update={"task": task}) for task in ("left", "left", "right", "other", "skipped")]
        recording = recording.changed(instrument_state={"metadata_schema": _SCHEMA, "plan": plan}, visits=visits)

        async def run_all() -> None:
            async with recorder.record(recording) as run:
                for i in range(4):
                    async with run.visit(i) as current:
                        if i == 0:
                            await index_acquisitions(
                                hub, STATION_ID, history, (await history.cursors())["acquisitions"]
                            )
                        await _capture(current, 4 if i == 3 else 10)

        with pytest.raises(CaptureError):
            await run_all()
        assert (await recorder.db.read(recorder.db.acquisitions.get, recording.id)).result == "failed"
        (started,) = await hub.read(hub.procedures.listed, a.id)
        assert started.status == "running"
        await index_acquisitions(hub, STATION_ID, history, (await history.cursors())["acquisitions"])

        left, right = await hub.read(hub.procedures.listed, a.id)
        assert (left.id, left.status, right.status) == (started.id, "completed", "completed")
        assert left.acquisition
        assert right.acquisition
        assert (left.acquisition.task_id, right.acquisition.task_id) == ("left", "right")
        assert left.acquisition.acquisition_id == right.acquisition.acquisition_id == str(recording.id)
        assert left.acquisition.station_id == STATION_ID
        (failed,) = await hub.read(hub.procedures.listed, b.id)
        assert failed.status == "failed"
        assert await hub.read(hub.procedures.listed, c.id) == []
        page = await hub.read(hub.samples.search, SampleQuery(sort="procedures", desc=True))
        assert [(s.id, s.procedure_count, s.run_count) for s in page.items] == [
            (a.id, 2, 1),
            (b.id, 1, 1),
            (c.id, 0, 0),
        ]
        assert page.items[0].last_procedure
        assert page.items[0].last_procedure.status == "completed"
        (unimaged,) = (await hub.read(hub.samples.search, SampleQuery(has_runs=False))).items
        assert unimaged.id == c.id

        repeat = _acquisition().changed(
            folder=PurePosixPath("runs/2"),
            instrument_state={"metadata_schema": _SCHEMA, "plan": plan[:1]},
            visits=visits[:1],
        )
        async with recorder.record(repeat) as run, run.visit(0) as current:
            await _capture(current, 10, folder=repeat.folder.as_posix())
        await index_acquisitions(hub, STATION_ID, history, (await history.cursors())["acquisitions"])
        page = await hub.read(hub.samples.search, SampleQuery(sort="runs", desc=True, has_runs=True))
        assert [(s.id, s.procedure_count, s.run_count) for s in page.items] == [(a.id, 3, 2), (b.id, 1, 1)]


async def test_an_operation_left_open_by_an_earlier_run_ends_at_the_next_start(tmp_path: Path) -> None:
    path = tmp_path / "records.sqlite3"
    someone = Operator(id="computer:someone", name="someone")
    with closing(StationDatabase(path)) as earlier:
        await earlier.write(earlier.operations.start, someone, "POST", "/sessions", None, None, None)
    with closing(StationDatabase(path)) as later:
        current = await later.write(later.operations.start, someone, "DELETE", "/sessions/closed", None, None, None)
        ended = await later.write(interrupt_open, later.operations)
    database = sqlite3.connect(path)
    rows = database.execute("SELECT seq, status, result FROM operations ORDER BY seq").fetchall()
    database.close()

    assert ended == 1
    earlier_row, current_row = rows
    assert earlier_row[:2] == (1, 500)
    problem = json.loads(earlier_row[2])
    assert problem["instance"] == "/sessions"
    assert problem["errors"][0]["code"] == "request.failed"
    assert current_row == (current, None, None)
