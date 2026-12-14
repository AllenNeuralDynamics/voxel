import asyncio
import datetime as dt
import json
import logging
import sqlite3
import uuid
from pathlib import Path, PurePosixPath

import pytest
from vxl_core.acquisition import Acquisition, Image, Operator, Visit, VisitRecording
from vxl_core.errors import CaptureError
from vxl_core.storage import LocalLocation, LocationRole, StorageSpec
from vxlib.imaging.writer import FrameRange
from vxlib.issues import Failure
from vxlib.vector import Transform, Vec3D

from vxl.station.acquisitions import ACQUISITION_FILE, LOG_FILE, RECORD_FOLDER
from vxl.station.records import StationRecords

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
        storage=StorageSpec(),
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": "exaspim-1"},
        instrument_state={"plan": [{"id": "brain", "metadata": {"notes": "left hemisphere"}}]},
        visits=[visit] * visits,
    )


async def _capture(visit: VisitRecording, frames: int) -> None:
    await visit.image_opened("camera", _LOCATION)
    await visit.frames("camera", frames)


async def _fail(error: BaseException) -> None:
    raise error


@pytest.fixture
def records(tmp_path: Path) -> StationRecords:
    return StationRecords(
        tmp_path / "records.sqlite3",
        resolve_root=lambda _spec: tmp_path / "data",
    )


def _file(tmp_path: Path, name: str = ACQUISITION_FILE) -> str:
    return (tmp_path / "data" / "runs/1" / RECORD_FOLDER / name).read_text(encoding="utf-8")


async def test_an_acquisition_records_each_visit_and_its_file_adds_the_statuses(
    records: StationRecords, tmp_path: Path
) -> None:
    acquisition = _acquisition(3)

    async def run_all() -> None:
        async with records.record(acquisition) as run:
            for index in range(3):
                async with run.visit(index) as visit:
                    await _capture(visit, 10 if index == 0 else 4)

    with pytest.raises(CaptureError):
        await run_all()

    stored = await records.acquisitions.get(acquisition.id)
    assert stored.status == "failed"
    assert [visit.status for visit in stored.visits] == ["completed", "failed", "skipped"]
    assert [visit.image_status("camera") for visit in stored.visits] == ["completed", "partial", "skipped"]
    assert ([failure.code for failure in stored.visits[1].failures], stored.failures) == (
        ["acquisition.frames_missing"],
        [],
    )
    assert Acquisition.model_validate_json(stored.model_dump_json(by_alias=True)) == stored

    written = json.loads(_file(tmp_path))
    assert (written["schema"], written["revision"], written["status"]) == (
        "voxel.acquisition/1",
        stored.revision,
        "failed",
    )
    assert written["visits"][1]["channels"]["gfp"]["camera"]["status"] == "partial"


async def test_capture_and_cleanup_errors_are_both_kept(records: StationRecords) -> None:
    acquisition = _acquisition()
    group = ExceptionGroup("visit 0", [TimeoutError("grab timed out"), RuntimeError("stack did not close")])
    with pytest.raises(ExceptionGroup):
        async with records.record(acquisition) as run, run.visit(0):
            await _fail(group)
    stored = await records.acquisitions.get(acquisition.id)
    (failure,) = stored.visits[0].failures  # a group is 1 error, with each of its errors in the cause
    assert (failure.msg, failure.cause[0].message) == (
        "Volume 0 failed.",
        "visit 0: TimeoutError: grab timed out | RuntimeError: stack did not close",
    )


async def test_a_failure_before_the_stacks_open_fails_the_visit(records: StationRecords) -> None:
    acquisition = _acquisition()
    stage = Failure(code="acquisition.stage", msg="the stage did not stop", loc=("x_axis",))
    with pytest.raises(CaptureError):
        async with records.record(acquisition) as run, run.visit(0):
            await _fail(CaptureError(stage))
    stored = await records.acquisitions.get(acquisition.id)
    assert (stored.visits[0].status, stored.visits[0].image_status("camera")) == ("failed", "failed")
    assert stored.visits[0].failures == [stage]


async def test_a_cancel_cancels_and_a_second_cancel_does_not_stop_the_ending_save(
    records: StationRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    acquisition = _acquisition(2)
    visiting, ending, second_cancel, ended = asyncio.Event(), asyncio.Event(), asyncio.Event(), asyncio.Event()
    save = records.acquisitions.save

    async def held_at_the_end(value: Acquisition, *, write_file: bool = True) -> bool:
        if value.result is None:
            return await save(value, write_file=write_file)
        ending.set()
        try:
            await second_cancel.wait()
            return await save(value, write_file=write_file)
        finally:
            ended.set()

    async def body() -> None:
        async with records.record(acquisition) as run, run.visit(0):
            visiting.set()
            await asyncio.sleep(10)

    monkeypatch.setattr(records.acquisitions, "save", held_at_the_end)
    task = asyncio.create_task(body())
    await visiting.wait()
    task.cancel()
    await ending.wait()
    task.cancel()
    second_cancel.set()
    await asyncio.gather(task, return_exceptions=True)
    await ended.wait()  # the 2nd cancel ends the task, and the ending save goes on without it

    stored = await records.acquisitions.get(acquisition.id)
    assert stored.status == "cancelled"
    assert [visit.status for visit in stored.visits] == ["cancelled", "skipped"]


@pytest.mark.parametrize("revision", [1, 2], ids=["after-the-first-save", "after-the-start-save"])
async def test_a_cancel_while_the_acquisition_starts_ends_it_cancelled(
    records: StationRecords,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    revision: int,
) -> None:
    acquisition = _acquisition(2)
    saved = asyncio.Event()
    save = records.acquisitions.save

    async def stopped_after_a_save(value: Acquisition, *, write_file: bool = True) -> bool:
        kept = await save(value, write_file=write_file)
        if value.revision == revision:
            saved.set()
            await asyncio.sleep(10)  # the station is still starting the acquisition when the cancel comes
        return kept

    async def body() -> None:
        async with records.record(acquisition) as run, run.visit(0):
            pass

    monkeypatch.setattr(records.acquisitions, "save", stopped_after_a_save)
    task = asyncio.create_task(body())
    await saved.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    stored = await records.acquisitions.get(acquisition.id)
    assert stored.status == "cancelled"
    assert [visit.status for visit in stored.visits] == ["skipped", "skipped"]
    assert (tmp_path / "data" / "runs/1" / RECORD_FOLDER / LOG_FILE).is_file()  # the log window closed and was written
    assert "could not be saved" not in caplog.text


async def test_a_failed_ending_save_keeps_the_real_error_and_the_next_start_interrupts(
    records: StationRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    acquisition = _acquisition()
    save = records.acquisitions.save

    async def full_disk(value: Acquisition, *, write_file: bool = True) -> bool:
        if value.result is not None:
            raise OSError("disk full")
        return await save(value, write_file=write_file)

    monkeypatch.setattr(records.acquisitions, "save", full_disk)
    with pytest.raises(TimeoutError, match="the real error"):
        async with records.record(acquisition):
            await _fail(TimeoutError("the real error"))
    monkeypatch.undo()

    assert await records.acquisitions.interrupt_open() == [acquisition.id]
    stored = await records.acquisitions.get(acquisition.id)
    assert (stored.status, stored.visits[0].status) == ("interrupted", "skipped")
    assert [failure.code for failure in stored.failures] == ["acquisition.interrupted"]


async def test_the_run_cannot_change_after_its_block(records: StationRecords) -> None:
    async with records.record(_acquisition()) as run, run.visit(0) as visit:
        await _capture(visit, 10)
    with pytest.raises(RuntimeError, match="has ended"):
        async with run.visit(0):
            pass


async def test_an_image_is_writing_until_it_closes_and_failed_when_its_visit_ends_without_a_close(
    records: StationRecords, tmp_path: Path
) -> None:
    acquisition = _acquisition(visits=2)
    async with records.record(acquisition) as run:
        async with run.visit(0) as visit:
            await _capture(visit, 10)
            before = run.value.visits[0].location_status("camera")
            await visit.image_closed("camera")
        async with run.visit(1) as visit:
            await _capture(visit, 10)

    stored = await records.acquisitions.get(acquisition.id)
    assert before == "writing"
    assert [visit.location_status("camera") for visit in stored.visits] == ["available", "failed"]
    assert [visit.image_status("camera") for visit in stored.visits] == ["completed", "completed"]
    written = json.loads(_file(tmp_path))
    statuses = [[where["status"] for where in v["channels"]["gfp"]["camera"]["locations"]] for v in written["visits"]]
    assert statuses == [["available"], ["failed"]]


async def test_after_a_crash_the_open_visit_is_interrupted_and_its_image_is_not_known_to_be_complete(
    records: StationRecords,
) -> None:
    acquisition = _acquisition(visits=2)
    run = records.record(acquisition)
    recording = await run.__aenter__()  # the station dies inside the visit: no block ever ends
    open_visit = recording.visit(0)  # kept, so it is not closed when it is collected
    visit = await open_visit.__aenter__()
    await _capture(visit, 6)

    assert await records.acquisitions.interrupt_open() == [acquisition.id]

    stored = await records.acquisitions.get(acquisition.id)
    assert [v.status for v in stored.visits] == ["interrupted", "skipped"]
    ended = stored.visits[0]
    assert (ended.image_status("camera"), ended.location_status("camera")) == ("partial", "failed")


async def test_progress_is_saved_without_a_file_write_and_an_older_snapshot_is_ignored(
    records: StationRecords, tmp_path: Path
) -> None:
    acquisition = _acquisition()
    seen: list[int] = []
    records.acquisitions.subscribe(lambda value: seen.append(value.revision))
    async with records.record(acquisition) as run, run.visit(0) as visit:
        await visit.image_opened("camera", _LOCATION)
        file_revision = json.loads(_file(tmp_path))["revision"]
        await visit.frames("camera", 5)
        assert json.loads(_file(tmp_path))["revision"] == file_revision  # saved, but no file write
        assert (await records.acquisitions.get(acquisition.id)).visits[0].progress == (5, 10)
        await visit.frames("camera", 10)
        older = run.value.model_copy(update={"revision": 2})
    assert seen == sorted(seen)
    assert not await records.acquisitions.save(older)


async def test_a_file_that_cannot_be_written_does_not_stop_the_acquisition(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where a folder should be", encoding="utf-8")
    records = StationRecords(tmp_path / "records.sqlite3", resolve_root=lambda _spec: blocked)
    acquisition = _acquisition()
    async with records.record(acquisition) as run, run.visit(0) as visit:
        await _capture(visit, 10)
    assert (await records.acquisitions.get(acquisition.id)).status == "completed"
    assert "could not be written" in caplog.text


async def test_the_log_window_follows_the_acquisition_and_its_end_writes_its_log(
    records: StationRecords, tmp_path: Path
) -> None:
    log = logging.getLogger("vxl.test_records")
    log.setLevel(logging.INFO)
    acquisition = _acquisition()
    async with records.logs.capture():
        log.info("before")
        async with records.record(acquisition) as run, run.visit(0) as visit:
            log.info("during")
            await _capture(visit, 10)
        log.info("after")
    messages = [json.loads(line)["message"] for line in _file(tmp_path, LOG_FILE).splitlines()]
    assert "during" in messages
    assert "before" not in messages
    assert "after" not in messages


async def test_dropped_frames_leave_gaps_and_only_unaccounted_frames_fail_a_visit(records: StationRecords) -> None:
    acquisition = _acquisition(2)

    async def run_all() -> None:
        async with records.record(acquisition) as run:
            async with run.visit(0) as visit:
                await _capture(visit, 6)
                await visit.frames_dropped("camera", [FrameRange(first=6, last=9)])
            async with run.visit(1) as visit:
                await _capture(visit, 6)
                await visit.frames_dropped("camera", [FrameRange(first=6, last=7)])

    with pytest.raises(CaptureError):
        await run_all()

    stored = await records.acquisitions.get(acquisition.id)
    assert [visit.status for visit in stored.visits] == ["completed", "failed"]
    assert [visit.image_status("camera") for visit in stored.visits] == ["gaps", "partial"]
    assert stored.visits[1].missing() == {"camera": 2}


async def test_each_save_of_a_run_moves_its_change_on_so_a_copy_can_ask_for_what_changed(
    records: StationRecords,
) -> None:
    acquisition = _acquisition()
    changes: list[int] = []
    database = sqlite3.connect(records.path)
    async with records.record(acquisition) as run, run.visit(0) as visit:
        changes.append(database.execute("SELECT change_seq FROM acquisitions").fetchone()[0])
        await _capture(visit, 10)
    changes.append(database.execute("SELECT change_seq FROM acquisitions").fetchone()[0])
    database.close()

    assert 0 < changes[0] < changes[1]


async def test_an_operation_left_open_by_an_earlier_run_ends_at_the_next_start(tmp_path: Path) -> None:
    path = tmp_path / "records.sqlite3"
    earlier = StationRecords(path, resolve_root=lambda _spec: tmp_path / "data")
    someone = Operator(id="computer:someone", name="someone")
    earlier.operations.start(someone, "POST", "/session:open", None, None, None).result()
    later = StationRecords(path, resolve_root=lambda _spec: tmp_path / "data")
    current = later.operations.start(someone, "POST", "/session:close", None, None, None).result()

    ended = await later.operations.interrupt_open()
    database = sqlite3.connect(path)
    rows = database.execute("SELECT seq, status FROM operations ORDER BY seq").fetchall()
    database.close()

    assert ended == 1
    assert rows == [(1, 500), (current, None)]  # the operation of this run is not touched
