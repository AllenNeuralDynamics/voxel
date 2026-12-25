"""Acquisitions on simulated devices that pass their trigger edges along the rig's wires."""

import asyncio
import copy
import datetime as dt
import json
import shutil
from collections.abc import AsyncIterator
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from ome_zarr_writer import ScaleLevel
from pydantic import ConfigDict
from rigup.device.handle import PropView
from vxl_app.station.acquisitions import StationAcquisitionRecorder
from vxl_spim.instrument import AcquisitionInfo, Microscope
from vxl_spim.plan import PlannedTask
from vxl_spim.state import SPIMState
from vxl_spim.task import SPIMTask
from vxlib.domain.machine import MachineSettings
from vxlib.domain.metadata import ImagingMetadata, Operator
from vxlib.issues import Level, Problem, RejectedError, StaleError, describe_chain
from vxlib.schema import new_id

from vxl.acquisition import Acquisition
from vxl.devices.camera import handle as camera_handle
from vxl.devices.camera.area import AreaCameraController
from vxl.devices.camera.simulated.simulated import SimulatedCamera
from vxl.devices.signals.generator.base import OwnClock
from vxl.instrument.folder import InstrumentFolder
from vxl.instrument.state import MetadataSchemaChoice
from vxl.machine import Machine
from vxl.storage import LocalLocation

from .support import make_recorder, simulated, template

ANA = Operator(id="computer:ana", name="ana")


def _wired(data: dict[str, Any]) -> dict[str, Any]:
    """``data`` on simulated devices that share the rig's wires: a small camera that waits for its trigger, a
    generator that plays on the wires, and stage axes that step on pulses and send them while they sweep."""
    data = simulated(data)
    devices = data["devices"]
    devices["sim_wiring"] = {"target": "vxl.devices.simulated.SimulatedWiring", "init": {"wiring": data["wiring"]}}
    devices["ao_main"]["init"]["wiring"] = "sim_wiring"
    devices["camera"]["init"] |= {
        "frame_source": {"sensor_size_px": {"x": 64, "y": 64}, "pixel_size_um": {"x": 6.5, "y": 6.5}},
        "wiring": "sim_wiring",
        "trigger_timeout_s": 2,
    }
    for axis in ("x_axis", "y_axis", "z_axis"):
        devices[axis]["init"]["wiring"] = "sim_wiring"
    return data


def _sweep_z(data: dict[str, Any]) -> dict[str, Any]:
    """``data`` with stage Z sweeping, its pulses starting each cycle of the generator."""
    data["wiring"]["z_axis"] = {"z_pulse": {"pin": "ttl_out", "to": ["ao_main/pfi0"], "kind": "digital"}}
    data["scan"] = {"axis": "z", "motion": "sweep", "pacer": "z_axis", "margin": "5 %"}
    return data


async def _open(
    data: dict[str, Any], tmp_path: Path, *, depth_um: float = 4, points: tuple[tuple[float, float], ...] = ((0, 0),)
) -> Microscope:
    folder = InstrumentFolder.create(template(data), "left", tmp_path)
    recorder = make_recorder(tmp_path / "records.sqlite3", tmp_path / "data")
    machine = Machine(MachineSettings(store=tmp_path / "data", scratch=tmp_path / "scratch", max_ram_fraction=0.1))
    microscope = Microscope(folder, recorder=recorder, machine=machine)
    await microscope.open()
    outline = {"kind": "explicit_points", "points": [{"x": x, "y": y} for x, y in points]}
    region = {"outline": outline, "bounds": [0, depth_um]}
    task = SPIMTask.complete({"id": "brain", "region": region, "profiles": ["gfp"]}, microscope.view.value.state.task)
    await microscope.add_task(task)
    await microscope.update_writer_settings(max_level=ScaleLevel.L2, batch_frames=4)  # a visit takes 2 batches
    return microscope


@pytest.fixture
async def stepping(config_data: dict[str, Any], tmp_path: Path) -> AsyncIterator[Microscope]:
    microscope = await _open(_wired(config_data), tmp_path)
    yield microscope
    await microscope.close()


@pytest.fixture
async def sweeping(config_data: dict[str, Any], tmp_path: Path) -> AsyncIterator[Microscope]:
    microscope = await _open(_wired(_sweep_z(config_data)), tmp_path)
    yield microscope
    await microscope.close()


async def _finish(microscope: Microscope) -> None:
    async with asyncio.timeout(20):
        while True:  # the run ends in the background: its activity is polled
            if not microscope.view.value.activities:
                return
            await asyncio.sleep(0.05)


def _recorder(microscope: Microscope) -> StationAcquisitionRecorder:
    recorder = microscope._recorder
    assert isinstance(recorder, StationAcquisitionRecorder)
    return recorder


async def _stored(microscope: Microscope, acquisition_id: UUID) -> Acquisition:
    db = _recorder(microscope).db
    return await db.read(db.acquisitions.get, acquisition_id)


async def test_local_image_records_the_camera_computer_in_sqlite_and_json(
    config_data: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    camera_id = new_id()
    (tmp_path / "voxel.yaml").write_text(f"machine:\n  id: {camera_id}\n")
    scope = await _open(_wired(config_data), tmp_path)
    try:
        acquisition_id = await scope.start_acquisition(ANA)
        await _finish(scope)
        stored = await _stored(scope, acquisition_id)
        location = stored.image_location(stored.visits[0].images()["camera"])
        assert isinstance(location, LocalLocation)
        assert location.computer_id == camera_id
        record = tmp_path / "data" / stored.folder / ".voxel" / "acquisition.json"
        exported = Acquisition.model_validate_json(record.read_text())
        assert exported.image_location(exported.visits[0].images()["camera"]) == location
    finally:
        await scope.close()


async def test_a_task_rule_is_applied_only_during_acquisition_and_saved_with_the_run(
    config_data: dict[str, Any], tmp_path: Path
) -> None:
    default = config_data["default"]
    default["positions"] = default["profiles"]["gfp"].pop("positions")
    scope = await _open(_wired(config_data), tmp_path, points=((-100, 0), (100, 0)))

    async def slot() -> int:
        values = await scope.get_device_properties("fw", ["state"])
        return values.results["state"].unwrap().value["slot"]

    try:
        original = scope.view.value.plan_fingerprint
        rule = {"axis": "x", "order": ["GFP", "RFP"], "at": [0]}
        await scope.execute("update_task", {"task_id": "brain", "positions": {"fw": rule}})
        changed = scope.view.value.plan_fingerprint
        assert changed not in (None, original)
        assert await slot() == 0
        await scope.update_task("brain", positions={})
        assert scope.view.value.plan_fingerprint == original
        await scope.undo()
        assert scope.view.value.plan_fingerprint == changed
        acquisition_id = await scope.start_acquisition(ANA, plan_fingerprint=changed)
        await _finish(scope)
        stored = await _stored(scope, acquisition_id)
        assert stored.status == "completed"
        saved = SPIMState.model_validate(stored.instrument_state)
        assert saved.positions == {"fw": "GFP"}
        assert saved.plan[0].positions == scope.view.value.state.plan[0].positions
        assert await slot() == 1
        await scope.apply_profile()
        assert await slot() == 0
    finally:
        await scope.close()


async def test_an_unknown_slot_in_a_task_rule_blocks_start_even_when_no_stop_uses_it(
    config_data: dict[str, Any], tmp_path: Path
) -> None:
    default = config_data["default"]
    default["positions"] = default["profiles"]["gfp"].pop("positions")
    scope = await _open(_wired(config_data), tmp_path)
    try:
        rule = {"axis": "x", "order": ["GFP", "missing"], "at": [1000]}
        await scope.execute("update_task", {"task_id": "brain", "positions": {"fw": rule}})
        with pytest.raises(RejectedError) as caught:
            await scope.start_acquisition(ANA)
        assert [p.loc for p in caught.value.problems] == [("plan", 0, "positions", "fw")]
    finally:
        await scope.close()


async def test_a_step_scan_takes_every_frame_and_records_a_completed_visit(
    stepping: Microscope, tmp_path: Path
) -> None:
    acquisition_id = await stepping.start_acquisition(ANA, name="beads")
    assert [activity.kind for activity in stepping.view.value.activities] == ["acquisition"]
    await _finish(stepping)

    stored = await _stored(stepping, acquisition_id)
    assert stored.status == "completed"
    assert [visit.image_status("camera") for visit in stored.visits] == ["completed"]
    location = stored.image_location(stored.visits[0].images()["camera"])
    assert stored.name == "beads"
    assert stored.folder.name.endswith("_beads")
    assert stored.visits[0].folder == PurePosixPath("brain")
    assert isinstance(location, LocalLocation)
    image = Path(location.path)
    assert image.as_posix().endswith(f"/{stored.folder}/brain/000000/gfp/gfp/camera.ome.zarr")
    attributes = json.loads((image / "zarr.json").read_text())["attributes"]
    assert attributes["voxel"] == {
        "acquisition": str(acquisition_id),
        "visit": 0,
        "task": "brain",
        "profile": "gfp",
        "channel": "gfp",
        "camera": "camera",
    }
    assert (tmp_path / "data" / stored.folder / ".voxel" / "acquisition.json").is_file()
    assert stored.visits[0].location_status("camera") == "available"
    assert stored.visits[0].images()["camera"].closed_at is not None
    assert stepping.view.value.power_mode == "full"
    position = (await stepping.stage_position())["z"]
    assert position == pytest.approx(stored.visits[0].images()["camera"].frames_total, abs=0.5)


@pytest.mark.slow
async def test_a_step_scan_runs_and_records_the_spacing_the_stage_can_step(
    config_data: dict[str, Any], tmp_path: Path
) -> None:
    config_data["default"]["profiles"]["gfp"]["spacing"] = 1.25
    data = _wired(config_data)
    for axis in ("x_axis", "y_axis", "z_axis"):
        data["devices"][axis]["init"]["resolution"] = {"move": 0.1, "steps": 0.1}
    microscope = await _open(data, tmp_path, depth_um=10)
    try:
        alerts = [(alert.code, alert.level, alert.msg) for alert in microscope.view.value.alerts]
        acquisition_id = await microscope.start_acquisition(ANA)
        await _finish(microscope)
        stored = await _stored(microscope, acquisition_id)
        position = (await microscope.stage_position())["z"]
    finally:
        await microscope.close()
    image = stored.visits[0].images()["camera"]
    msg = "Spacing 1.25 µm is rounded to 1.2 µm: z_axis moves in steps of 0.1 µm."
    assert ("profile.spacing.rounded", Level.WARNING, msg) in alerts
    assert stored.status == "completed"
    assert image.transform.steps[0].z == 1.2
    assert position == pytest.approx(1.2 * image.frames_total, abs=0.05)


@pytest.mark.slow
async def test_an_image_whose_close_fails_is_failed_at_its_location(
    stepping: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(controller: AreaCameraController) -> None:
        raise OSError(f"the disk of {controller.device.id} is full")

    monkeypatch.setattr(AreaCameraController, "_close_image", broken)
    acquisition_id = await stepping.start_acquisition(ANA)
    await _finish(stepping)

    stored = await _stored(stepping, acquisition_id)
    visit = stored.visits[0]
    assert visit.status == "failed"
    assert "the disk of camera is full" in describe_chain(visit.failures[0].cause)
    assert (visit.image_status("camera"), visit.location_status("camera")) == ("completed", "failed")


@pytest.mark.slow
async def test_a_stop_while_the_images_close_lets_them_close_and_records_them_available(
    stepping: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    close = AreaCameraController._close_image
    closing = asyncio.Event()

    async def slow(controller: AreaCameraController) -> None:
        closing.set()
        await asyncio.sleep(1.0)
        await close(controller)

    monkeypatch.setattr(AreaCameraController, "_close_image", slow)
    acquisition_id = await stepping.start_acquisition(ANA)
    async with asyncio.timeout(20):
        await closing.wait()
    await stepping.stop_acquisition()

    stored = await _stored(stepping, acquisition_id)
    visit = stored.visits[0]
    assert (stored.status, visit.status) == ("cancelled", "cancelled")
    assert (visit.image_status("camera"), visit.location_status("camera")) == ("completed", "available")


@pytest.mark.slow
async def test_a_scan_that_fails_keeps_its_frame_count_and_its_closed_image(
    stepping: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    wait = Microscope._wait_for_batches
    batches: list[int] = []

    async def fails_after_the_first(microscope: Microscope, cameras: Any, numbers: Any) -> None:
        await wait(microscope, cameras, numbers)
        batches.append(1)
        raise RuntimeError("the stage faulted")

    monkeypatch.setattr(Microscope, "_wait_for_batches", fails_after_the_first)
    acquisition_id = await stepping.start_acquisition(ANA)
    await _finish(stepping)

    stored = await _stored(stepping, acquisition_id)
    visit = stored.visits[0]
    assert [failure.msg for failure in visit.failures] == ["Volume 0 failed."]
    assert "RuntimeError: the stage faulted" in describe_chain(visit.failures[0].cause)
    assert visit.images()["camera"].frames_collected == 4  # the first batch
    assert (visit.image_status("camera"), visit.location_status("camera")) == ("partial", "available")


async def test_a_run_after_a_batch_that_failed_takes_every_frame(
    stepping: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    grab = SimulatedCamera._grab_frame
    grabs = 0

    def fails_the_second(camera: SimulatedCamera, out: Any) -> None:
        nonlocal grabs
        grabs += 1
        if grabs == 2:
            raise RuntimeError("the camera lost a frame")
        grab(camera, out)

    monkeypatch.setattr(SimulatedCamera, "_grab_frame", fails_the_second)
    first = await stepping.start_acquisition(ANA, name="first")
    await _finish(stepping)
    second = await stepping.start_acquisition(ANA, name="second")
    await _finish(stepping)

    assert (await _stored(stepping, first)).status == "failed"
    assert (await _stored(stepping, second)).status == "completed"


@pytest.mark.slow
async def test_a_camera_that_stops_answering_while_its_image_closes_fails_the_image_and_does_not_hang(
    stepping: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = asyncio.Event()
    read = PropView.get

    async def hangs(_controller: AreaCameraController) -> None:
        gone.set()
        await asyncio.sleep(3600)

    async def get(view: PropView[Any]) -> Any:
        if gone.is_set() and view.name == "capture":
            raise ConnectionError("transport closed")
        return await read(view)

    monkeypatch.setattr(AreaCameraController, "_close_image", hangs)
    monkeypatch.setattr(PropView, "get", get)
    monkeypatch.setattr(camera_handle, "_RECHECK_S", 0.05)
    acquisition_id = await stepping.start_acquisition(ANA)
    await _finish(stepping)

    stored = await _stored(stepping, acquisition_id)
    visit = stored.visits[0]
    assert visit.status == "failed"
    assert "camera stopped answering" in describe_chain(visit.failures[0].cause)
    assert visit.location_status("camera") == "failed"


@pytest.mark.slow
async def test_a_sweep_takes_every_frame_on_the_stage_pulses(sweeping: Microscope) -> None:
    acquisition_id = await sweeping.start_acquisition(ANA)
    await _finish(sweeping)

    stored = await _stored(sweeping, acquisition_id)
    assert stored.status == "completed", stored.visits[0].failures
    assert [visit.image_status("camera") for visit in stored.visits] == ["completed"]


@pytest.fixture(params=["step", pytest.param("sweep", marks=pytest.mark.slow)])
async def scanning(
    request: pytest.FixtureRequest, config_data: dict[str, Any], tmp_path: Path
) -> AsyncIterator[Microscope]:
    data = _wired(config_data) if request.param == "step" else _wired(_sweep_z(config_data))
    microscope = await _open(data, tmp_path)
    yield microscope
    await microscope.close()


async def test_a_preview_after_a_run_plays_on_the_generators_own_clock(scanning: Microscope) -> None:
    """A run loads the generators with its own cycles: a counted run for a step, 1 cycle on each stage pulse for a
    sweep. The preview after it plays without end, as one before it does."""
    await scanning.start_acquisition(ANA)
    await _finish(scanning)
    await scanning.start_preview()

    cycle = await scanning._hal.signal_generator("ao_main").get_cycle()
    assert cycle is not None
    assert cycle.start == OwnClock()


async def test_during_a_run_its_progress_shows_edits_and_device_actions_are_refused_and_a_stop_cancels_it(
    stepping: Microscope,
) -> None:
    acquisition_id = await stepping.start_acquisition(ANA)
    info = stepping.view.value.activities[0]
    assert isinstance(info, AcquisitionInfo)
    assert info.acquisition_id == acquisition_id
    shown = stepping.view.value.model_dump(mode="json", include={"activities"})["activities"][0]
    assert shown == {
        "kind": "acquisition",
        "acquisition_id": str(acquisition_id),
        "visit": 0,
        "visits": 1,
        "stopping": False,
    }

    with pytest.raises(RejectedError, match="already running"):
        await stepping.start_acquisition(ANA)
    with pytest.raises(Exception, match="while acquisition is running"):
        await stepping.update_profile("gfp", spacing=2.0)
    with pytest.raises(Exception, match="while acquisition is running"):
        await stepping.execute_device_command("fw", "move_to", ["RFP"])
    with pytest.raises(Exception, match="while acquisition is running"):
        await stepping.set_power_mode("dim")

    await stepping.stop_acquisition()
    assert stepping.view.value.activities == ()
    stored = await _stored(stepping, acquisition_id)
    assert stored.status == "cancelled"


class _SubjectImaging(ImagingMetadata):
    model_config = ConfigDict(title="Subject imaging")

    subject: str


async def test_a_task_with_empty_required_metadata_refuses_the_start(stepping: Microscope) -> None:
    body = _SubjectImaging.schema_document()
    await stepping.set_metadata_schema(MetadataSchemaChoice(type_id="subject-imaging", version=1, body=body))

    with pytest.raises(RejectedError, match="Subject is empty") as caught:
        await stepping.start_acquisition(ANA)

    assert [problem.loc for problem in caught.value.problems] == [("plan", 0, "metadata", "subject")]
    assert stepping.view.value.activities == ()


async def test_a_task_left_outside_a_narrowed_specimen_range_stops_only_the_start(
    config_data: dict[str, Any], tmp_path: Path
) -> None:
    data = _wired(config_data)
    first = await _open(copy.deepcopy(data), tmp_path)
    await first.close()
    data["stage"]["x"]["specimen"] = [100, 200]
    folder = InstrumentFolder.create(template(data), "right", tmp_path)
    shutil.copy(tmp_path / "left.voxel" / "state.json", folder.home / "state.json")
    recorder = make_recorder(tmp_path / "records.sqlite3", tmp_path / "data")
    machine = Machine(MachineSettings(store=tmp_path / "data", scratch=tmp_path / "scratch", max_ram_fraction=0.1))
    microscope = Microscope(InstrumentFolder.read(folder.home), recorder=recorder, machine=machine)
    await microscope.open()
    try:
        alerts = [(alert.code, alert.level) for alert in microscope.view.value.alerts]
        with pytest.raises(RejectedError) as caught:
            await microscope.start_acquisition(ANA)
        await microscope.update_profile("gfp", spacing=2.0)
    finally:
        await microscope.close()

    assert ("task.region.outside_specimen", Level.ERROR) in alerts
    assert [problem.code for problem in caught.value.problems] == ["task.region.outside_specimen"]


async def test_a_run_past_the_stage_limits_refuses_the_start(config_data: dict[str, Any], tmp_path: Path) -> None:
    microscope = await _open(_wired(config_data), tmp_path, points=((0, 60_000),))
    try:
        with pytest.raises(RejectedError) as caught:
            await microscope.start_acquisition(ANA)
    finally:
        await microscope.close()

    (problem,) = caught.value.problems
    assert (problem.code, problem.loc) == ("task.plan.outside_limits", ("plan", 0, "region"))
    assert problem.msg == ("Task brain goes to y 60000 to 60000 µm, past the stage limits -50000 to 50000 µm.")


@pytest.mark.slow
async def test_the_start_runs_the_plan_that_was_shown_and_refuses_one_that_changed_since(stepping: Microscope) -> None:
    shown = stepping.view.value.plan_fingerprint
    await stepping.update_profile("gfp", spacing=2.0)
    view = stepping.view.value
    planned = view.planned_tasks["brain"]
    assert isinstance(planned, PlannedTask)
    assert (planned.scan.frames, len(planned.stops)) == ({"gfp": 3}, 1)
    assert view.plan_fingerprint not in (None, shown)

    with pytest.raises(StaleError):
        await stepping.start_acquisition(ANA, plan_fingerprint=shown)
    acquisition_id = await stepping.start_acquisition(ANA, plan_fingerprint=view.plan_fingerprint)
    await _finish(stepping)

    stored = await _stored(stepping, acquisition_id)
    assert stored.visits[0].images()["camera"].frames_total == 3


async def test_the_plan_is_1_topic_for_each_task_and_each_footprint(stepping: Microscope) -> None:
    view = stepping.view.value
    topics = view.model_topics()

    (footprint_id,) = view.footprints
    task, footprint = view.model_dump_topic("planned_tasks.brain"), view.model_dump_topic(f"footprints.{footprint_id}")
    assert isinstance(task, dict)
    assert isinstance(footprint, dict)
    assert task["stops"] == [[0, 0, 0]]
    assert footprint["size_px"] == {"rows": 64, "columns": 64}
    assert isinstance(topics["plan_fingerprint"], str)
    assert "planned_tasks" not in topics


async def test_a_task_saved_before_the_open_is_planned_once_the_cameras_report(
    config_data: dict[str, Any], tmp_path: Path
) -> None:
    first = await _open(_wired(config_data), tmp_path)
    shown = first.view.value.plan_fingerprint
    await first.close()

    folder = InstrumentFolder.read(next(tmp_path.rglob("rig.yaml")).parent)
    recorder = make_recorder(tmp_path / "again.sqlite3", tmp_path / "data")
    machine = Machine(MachineSettings(store=tmp_path / "data", scratch=tmp_path / "scratch", max_ram_fraction=0.1))
    again = Microscope(folder, recorder=recorder, machine=machine)
    assert isinstance(again.view.value.planned_tasks["brain"], Problem)  # no camera has reported yet
    await again.open()
    try:
        assert isinstance(again.view.value.planned_tasks["brain"], PlannedTask)
        assert again.view.value.plan_fingerprint == shown
    finally:
        await again.close()


@pytest.mark.slow
async def test_a_step_scan_paced_by_the_program_takes_every_frame(config_data: dict[str, Any], tmp_path: Path) -> None:
    config_data["scan"] = {"axis": "z", "motion": "step", "pacer": "software"}
    microscope = await _open(_wired(config_data), tmp_path)
    try:
        acquisition_id = await microscope.start_acquisition(ANA)
        await _finish(microscope)
        stored = await _stored(microscope, acquisition_id)
    finally:
        await microscope.close()
    assert stored.status == "completed", stored.visits[0].failures
    assert [visit.image_status("camera") for visit in stored.visits] == ["completed"]


@pytest.mark.slow
async def test_progress_reaches_the_record_while_a_visit_runs(config_data: dict[str, Any], tmp_path: Path) -> None:
    microscope = await _open(_wired(config_data), tmp_path, depth_um=19)  # 20 frames of 100 ms: longer than 1 save
    written: list[int] = []

    def seen(acquisition: Acquisition | None) -> None:
        if acquisition is None:
            return
        visit = acquisition.visits[0]
        if visit.result is None:
            written.append(visit.images()["camera"].frames_collected)

    unsubscribe = _recorder(microscope).newest_acquisition.subscribe(seen)
    try:
        await microscope.start_acquisition(ANA)
        await _finish(microscope)
    finally:
        unsubscribe()
        await microscope.close()
    assert any(0 < frames < 20 for frames in written), written


@pytest.mark.slow
async def test_an_alternating_scan_steps_every_2nd_stop_back_down(config_data: dict[str, Any], tmp_path: Path) -> None:
    config_data["default"]["task"]["path"]["scan"] = {"z": "alternate"}
    microscope = await _open(_wired(config_data), tmp_path, points=((0, 0), (500, 0)))
    try:
        acquisition_id = await microscope.start_acquisition(ANA)
        await _finish(microscope)
        stored = await _stored(microscope, acquisition_id)
        position = (await microscope.stage_position())["z"]
    finally:
        await microscope.close()
    assert [visit.status for visit in stored.visits] == ["completed", "completed"]
    steps = [visit.images()["camera"].transform.steps[0].z for visit in stored.visits]
    assert steps == [1.0, -1.0]
    assert position == pytest.approx(-1.0, abs=0.5)  # the 2nd stop steps from 4 µm down, 1 step past its last frame


async def test_a_writer_that_does_not_fit_in_memory_refuses_the_start_and_keeps_the_preview(
    stepping: Microscope,
) -> None:
    await stepping.update_writer_settings(batch_frames=10_000_000)  # frames of 64 x 64 px: about 80 GB per batch
    await stepping.start_preview()

    with pytest.raises(RejectedError, match="Lower Batch frames or Pyramid level") as caught:
        await stepping.start_acquisition(ANA)

    assert [(problem.code, problem.loc) for problem in caught.value.problems] == [("writer.memory", ("writer",))]
    assert [activity.kind for activity in stepping.view.value.activities] == ["preview"]


async def test_a_local_run_needs_its_images_on_the_disk_of_the_cameras_computer(stepping: Microscope) -> None:
    await stepping._sizings.refresh()
    (space,) = stepping.view.value.storage_space

    assert space.disk is not None
    assert space.cameras == ["camera"]
    assert space.needed_bytes == space.raw_bytes > 0
    assert space.fits


async def test_a_run_folder_that_a_camera_finds_where_it_writes_refuses_the_start(
    stepping: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders = stepping._folders

    def made_first(name: str | None, started: dt.datetime | None) -> Any:
        run, tasks, problems = folders(name, started)
        (MachineSettings.load().store / run).mkdir(parents=True)  # where the camera's computer writes
        return run, tasks, problems

    monkeypatch.setattr(stepping, "_folders", made_first)
    with pytest.raises(RejectedError, match="already exists") as caught:  # a name no other test's run has
        await stepping.start_acquisition(ANA, name="taken")

    assert [problem.code for problem in caught.value.problems] == ["acquisition.folder.exists"]
    assert not stepping.view.value.activities


async def test_a_run_that_would_fill_its_disk_is_an_alert_and_refuses_the_start(
    stepping: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("vxl.devices.camera.area.shutil.disk_usage", lambda _path: SimpleNamespace(free=1000))
    await stepping._sizings.refresh()

    assert [(alert.code, alert.loc) for alert in stepping.view.value.alerts] == [("storage.space", ("storage",))]

    with pytest.raises(RejectedError, match=r"and it has 0\.0 GB free") as caught:
        await stepping.start_acquisition(ANA)

    assert [(problem.code, problem.loc) for problem in caught.value.problems] == [("storage.space", ("storage",))]
    assert not stepping.view.value.activities


async def test_the_folder_preview_names_the_run_and_each_task_with_a_placeholder_for_the_start_time(
    stepping: Microscope,
) -> None:
    folders = await stepping.acquisition_folders("beads")

    assert folders.run == f"{stepping.name}_{{start time}}_beads"
    assert folders.tasks == {"brain": f"{folders.run}/brain"}
