"""A Z-stack scan: every strip is scanned once at each Z plane, and Z is parked before and after the stage moves."""

import asyncio
import threading
from typing import Any

import pytest
from rigup.device.handle import PropView
from seqsweep.devices.scan_controller.simulated import SimulatedScanController
from seqsweep.devices.z_stage.simulated import SimulatedZStage
from seqsweep.seqsweep import SeqSweep

from .support import make_config, make_rig

FAST = {"time_scale": 0.001}  # the simulated pass lasts time_scale seconds
JOB: dict[str, Any] = {
    "chambers": [1],
    "num_strips": 2,
    "scan_start_mm": 125.0,
    "scan_end_mm": 178.75,
    "scan_margin_mm": 6.0,
    "line_rate_hz": 470000,
    "base_z_um": 5000,
    "num_z_planes": 3,
    "z_step_um": 500,
}
Event = tuple[Any, ...]


def record_motion(monkeypatch: pytest.MonkeyPatch) -> list[Event]:
    """Record every XY move, XY home, Z move and abort of the simulated stages, in the order they happen."""
    events: list[Event] = []
    xy_move_abs, go_home, z_move_abs = (
        SimulatedScanController.move_abs,
        SimulatedScanController.go_home,
        SimulatedZStage.move_abs,
    )
    xy_abort, z_abort = SimulatedScanController.abort, SimulatedZStage.abort

    def recording_xy_move_abs(self, x_mm, y_mm, velocity_mm_s=None):
        events.append(("xy", x_mm, y_mm))
        xy_move_abs(self, x_mm, y_mm, velocity_mm_s)

    def recording_go_home(self):
        events.append(("home",))
        go_home(self)

    def recording_z_move_abs(self, z_um, velocity_mm_s=None):
        events.append(("z", z_um))
        z_move_abs(self, z_um, velocity_mm_s)

    def recording_xy_abort(self):
        events.append(("abort", "xy"))
        xy_abort(self)

    def recording_z_abort(self):
        events.append(("abort", "z"))
        z_abort(self)

    monkeypatch.setattr(SimulatedScanController, "abort", recording_xy_abort)
    monkeypatch.setattr(SimulatedZStage, "abort", recording_z_abort)
    monkeypatch.setattr(SimulatedScanController, "move_abs", recording_xy_move_abs)
    monkeypatch.setattr(SimulatedScanController, "go_home", recording_go_home)
    monkeypatch.setattr(SimulatedZStage, "move_abs", recording_z_move_abs)
    return events


def run_job(job: dict[str, Any], events: list[Event]) -> tuple[dict[str, Any], list[Event]]:
    """Run the job to its end; give its status and the motion events up to then, before ``close()`` adds its own."""

    async def run() -> tuple[dict[str, Any], list[Event]]:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST)))
        await seqsweep.open()
        events.clear()  # the open parks Z and homes XY; these tests look at what comes after
        try:
            await seqsweep.start_acquisition(job)
            assert seqsweep._scan_task is not None
            await seqsweep._scan_task
            return await seqsweep.check_job_status(), list(events)
        finally:
            await seqsweep.close()

    return asyncio.run(run())


def test_every_strip_is_scanned_at_every_z_plane_then_z_is_parked(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)
    status, motion = run_job(JOB, events)
    assert status["status"] == "finished", status["error"]
    z_moves = [z for kind, *rest in motion if kind == "z" for z in rest]
    assert z_moves == [7000] + [5000, 5500, 6000] * 2 + [
        7000
    ]  # park first, 2 strips of 3 planes going up, park at the end


def test_xy_moves_before_z_for_each_plane_and_z_is_parked_before_xy_homes(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)
    _, motion = run_job(JOB, events)
    kinds = [event[0] for event in motion]
    # Z up and XY home before the scan; then XY to the strip start and Z to the plane, for each plane; then Z up
    # before XY goes home, so the sample is clear when the XY stage moves
    assert kinds == ["z", "home"] + ["xy", "z"] * 6 + ["z", "home"]


def test_the_planes_of_a_strip_share_one_xy_position_and_each_strip_has_its_own(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)
    _, motion = run_job(JOB, events)
    xy = [event[1:] for event in motion if event[0] == "xy"]
    assert xy[0] == xy[1] == xy[2]
    assert xy[3] == xy[4] == xy[5]
    assert xy[0] != xy[3]


def test_a_single_plane_job_visits_one_plane_per_strip(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)
    job = {**JOB, "num_z_planes": 1, "z_step_um": 0}
    _, motion = run_job(job, events)
    z_moves = [z for kind, *rest in motion if kind == "z" for z in rest]
    assert z_moves == [7000, 5000, 5000, 7000]


def test_two_overlapping_starts_launch_only_one_scan(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)
    prop_get = PropView.get

    async def yielding_get(self):  # a remote property read suspends, so another call can run meanwhile
        await asyncio.sleep(0)
        return await prop_get(self)

    monkeypatch.setattr(PropView, "get", yielding_get)

    async def run() -> tuple[list[object], int]:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST)))
        await seqsweep.open()
        events.clear()  # the open homes XY; these tests look at what comes after
        try:
            # Both calls pass the running-scan check before either has created its scan
            results = await asyncio.gather(
                seqsweep.start_acquisition(JOB), seqsweep.start_acquisition(JOB), return_exceptions=True
            )
            assert seqsweep._scan_task is not None
            await seqsweep._scan_task  # the tracked scan is the only one, so close() can stop it
            return results, sum(1 for event in events if event[0] == "home")  # before close() homes too
        finally:
            await seqsweep.close()

    results, homes = asyncio.run(run())
    refused = [r for r in results if isinstance(r, RuntimeError)]
    assert len(refused) == 1
    assert "busy" in str(refused[0])
    assert homes == 2  # one scan homes before and after; two scans would home four times


def start_job(job: dict[str, Any]) -> None:
    """Open the rig and start the job, but do not wait for the scan: for jobs that must be refused."""

    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST)))
        await seqsweep.open()
        try:
            await seqsweep.start_acquisition(job)
        finally:
            await seqsweep.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "z_plane",
    [
        {"base_z_um": 2999.0, "num_z_planes": 1, "z_step_um": 0},  # the only plane is too close to the sample
        {"base_z_um": 7001.0, "num_z_planes": 1, "z_step_um": 0},  # and too far
        {"base_z_um": 6500.0, "num_z_planes": 3, "z_step_um": 500},  # the last plane (7500) is too far
        {"base_z_um": 2500.0, "num_z_planes": 2, "z_step_um": 500},  # the first plane (2500) is too close
    ],
)
def test_a_job_with_a_plane_outside_the_z_limits_is_refused_before_anything_moves(
    monkeypatch: pytest.MonkeyPatch, z_plane: dict[str, Any]
):
    events = record_motion(monkeypatch)
    with pytest.raises(ValueError, match=r"outside the Z stage limits \[3000, 7000\]"):
        start_job({**JOB, **z_plane})
    assert [event for event in events if event[0] == "xy"] == []  # no strip was reached
    assert {event for event in events if event[0] == "z"} <= {("z", 7000)}  # Z never went to a plane


@pytest.mark.parametrize(
    "z_plane",
    [
        {"base_z_um": 7000.0, "num_z_planes": 1, "z_step_um": 0},  # the travel maximum itself
        {"base_z_um": 3000.0, "num_z_planes": 2, "z_step_um": 500},  # the first plane is the safe minimum
        {"base_z_um": 6500.0, "num_z_planes": 2, "z_step_um": 500},  # the last plane is the travel maximum
    ],
)
def test_planes_on_the_z_limits_are_accepted(monkeypatch: pytest.MonkeyPatch, z_plane: dict[str, Any]):
    events = record_motion(monkeypatch)
    status, _ = run_job({**JOB, "num_strips": 1, **z_plane}, events)
    assert status["status"] == "finished", status["error"]


def test_close_parks_z_and_then_homes_xy(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)

    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig()))
        await seqsweep.open()
        events.clear()  # the open parks Z and homes XY; these tests look at what comes after
        z_stage = seqsweep._hal.z_stage
        await z_stage.move_abs(5000)
        await z_stage.await_movement()
        await seqsweep.close()

    asyncio.run(run())
    motion = [event for event in events if event[0] != "abort"]
    assert motion == [("z", 5000), ("z", 7000), ("home",)]  # the sample is clear before the XY stage moves


def test_close_does_not_move_xy_when_z_cannot_be_parked(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)

    def stuck_move_abs(*_args, **_kwargs):
        raise RuntimeError("Z is stuck")

    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig()))
        await seqsweep.open()
        events.clear()  # the open homed XY; the question is the close
        monkeypatch.setattr(SimulatedZStage, "move_abs", stuck_move_abs)  # Z gets stuck once the rig is open
        await seqsweep.close()  # must still close the rig

    asyncio.run(run())
    assert ("home",) not in events  # Z may still be down, so XY stays where it is


def test_a_failed_pass_aborts_both_stages(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)

    def failing_run(*_args, **_kwargs):
        raise RuntimeError("pass failed")

    monkeypatch.setattr(SimulatedScanController, "run", failing_run)
    status, motion = run_job(JOB, events)
    assert status["status"] == "failed"
    assert status["error"] == "pass failed"
    assert {event for event in motion if event[0] == "abort"} == {("abort", "xy"), ("abort", "z")}


def test_closing_during_a_scan_aborts_both_stages_then_parks_z_before_homing_xy(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)

    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig(acs_init={"time_scale": 0.5})))
        await seqsweep.open()
        events.clear()  # the open parks Z and homes XY; these tests look at what comes after
        await seqsweep.start_acquisition(JOB)
        await asyncio.sleep(0.2)  # inside the first pass
        await seqsweep.close()

    asyncio.run(run())
    motion = [event for event in events if event[0] != "abort"]
    assert motion[-2:] == [("z", 7000), ("home",)]  # Z up, then XY home
    last_abort = max(i for i, event in enumerate(events) if event[0] == "abort")
    assert {event for event in events if event[0] == "abort"} == {("abort", "xy"), ("abort", "z")}
    assert last_abort < events.index(("home",), len(events) - 3)  # both stages were stopped before they were moved


def test_a_hung_abort_does_not_stop_the_other_abort_or_the_end_of_the_scan_cleanup(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)
    release = threading.Event()

    def failing_run(*_args, **_kwargs):
        raise RuntimeError("pass failed")

    def hanging_xy_abort(_self):
        events.append(("abort", "xy"))  # recorded on entry: the callback really ran, and now never answers
        release.wait(10)

    monkeypatch.setattr(SimulatedScanController, "run", failing_run)
    monkeypatch.setattr(SimulatedScanController, "abort", hanging_xy_abort)

    async def run() -> dict[str, Any]:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST, abort_timeout_s=0.3)))
        await seqsweep.open()
        try:
            await seqsweep.start_acquisition(JOB)
            assert seqsweep._scan_task is not None
            await asyncio.wait_for(seqsweep._scan_task, timeout=3)  # the cleanup must not wait for the hung abort
            return await seqsweep.check_job_status()
        finally:
            release.set()
            await seqsweep.close()

    status = asyncio.run(run())
    assert status["status"] == "failed"
    assert status["error"] == "pass failed"
    assert ("abort", "xy") in events  # the hung abort was entered, not skipped
    assert ("abort", "z") in events  # the Z abort ran although the XY abort never returned
    # TODO: close() after a hung abort waits for the home behind the blocked thread; see the TODO in _shutdown


def test_a_failing_abort_does_not_stop_the_other_abort_or_hide_the_pass_error(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)

    def failing_run(*_args, **_kwargs):
        raise RuntimeError("pass failed")

    def failing_xy_abort(_self):
        events.append(("abort", "xy"))
        raise RuntimeError("abort failed")

    monkeypatch.setattr(SimulatedScanController, "run", failing_run)
    monkeypatch.setattr(SimulatedScanController, "abort", failing_xy_abort)
    status, motion = run_job(JOB, events)
    assert status["error"] == "pass failed"  # the abort error is logged, not raised over the pass error
    assert {event for event in motion if event[0] == "abort"} == {("abort", "xy"), ("abort", "z")}


def test_new_work_is_refused_while_close_is_shutting_down(monkeypatch: pytest.MonkeyPatch):
    record_motion(monkeypatch)
    park_may_finish = threading.Event()
    z_move_abs = SimulatedZStage.move_abs

    def slow_z_move_abs(self, z_um, velocity_mm_s=None):
        park_may_finish.wait(5)  # close() is held here, parking Z
        z_move_abs(self, z_um, velocity_mm_s)

    monkeypatch.setattr(SimulatedZStage, "move_abs", slow_z_move_abs)

    async def run() -> SeqSweep:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST)))
        await seqsweep.open()
        closing = asyncio.create_task(seqsweep.close())
        try:
            await asyncio.sleep(0.1)  # close() is now parking Z
            with pytest.raises(RuntimeError, match="busy"):
                await seqsweep.start_acquisition(JOB)
            with pytest.raises(RuntimeError, match="busy"):
                await seqsweep.stage_move_abs(150.0, 200.0)
        finally:
            park_may_finish.set()
            await closing
        return seqsweep

    seqsweep = asyncio.run(run())
    assert seqsweep._scan_task is not None
    assert seqsweep._scan_task.done()  # the only task is the shutdown, so no scan was launched


def test_overlapping_closes_share_one_shutdown(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)

    async def run() -> None:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST)))
        await seqsweep.open()
        events.clear()  # the open parks Z and homes XY; these tests look at what comes after
        await asyncio.gather(seqsweep.close(), seqsweep.close())  # the second must not cancel the first

    asyncio.run(run())
    assert events.count(("z", 7000)) == 1  # one park
    assert events.count(("home",)) == 1  # one home


def test_the_rig_can_be_reopened_and_used_after_close(monkeypatch: pytest.MonkeyPatch):
    events = record_motion(monkeypatch)

    async def run() -> dict[str, Any]:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST)))
        await seqsweep.open()
        await seqsweep.close()
        await seqsweep.open()
        events.clear()  # the open parks Z and homes XY; these tests look at what comes after
        try:
            await seqsweep.start_acquisition(JOB)
            assert seqsweep._scan_task is not None
            await seqsweep._scan_task
            return await seqsweep.check_job_status()
        finally:
            await seqsweep.close()

    assert asyncio.run(run())["status"] == "finished"
    assert events  # the second session ran


def test_a_start_that_resumes_after_close_has_finished_is_refused(monkeypatch: pytest.MonkeyPatch):
    record_motion(monkeypatch)
    prop_get = PropView.get

    async def late_limits_get(self):
        value = await prop_get(self)
        if self._name == "limits_um":
            await asyncio.sleep(0.5)  # the read is answered, but the caller resumes late
        return value

    monkeypatch.setattr(PropView, "get", late_limits_get)

    async def run() -> dict[str, Any]:
        seqsweep = SeqSweep(make_config(make_rig(acs_init=FAST)))
        await seqsweep.open()
        starting = asyncio.create_task(seqsweep.start_acquisition(JOB))
        await asyncio.sleep(0.1)  # the start is waiting on the limits read
        await seqsweep.close()  # runs to the end meanwhile
        with pytest.raises(RuntimeError, match="busy or closed"):
            await starting
        return await seqsweep.check_job_status()

    assert asyncio.run(run())["status"] != "running"  # no scan was launched on the closed rig
