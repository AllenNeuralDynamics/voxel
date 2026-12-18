import asyncio
import logging
import time
from typing import Any

from seqsweep.devices.z_stage.base import ZLimits
from seqsweep.hal import HAL
from seqsweep.job_model import DerivedScan, ScanDirection, ScanJob, ScanPassConfig, ScanTraversal, strip_direction
from seqsweep.seqsweep_config_model import SeqSweepInstrumentConfig


class SeqSweep:
    """Runs scan jobs on the SeqSweep rig in the background.

    Async like Voxel's ``Instrument``: the router cannot serve coroutines, so it serves ``SeqSweepRpc``, which
    runs these methods on a loop thread. Lifecycle: ``await open()`` builds the rig, ``await close()`` aborts any
    scan and closes it. A job moves ``running`` → ``finished`` / ``paused`` / ``failed``;
    ``reset()`` returns to ``idle`` from any state.
    """

    def __init__(self, config: SeqSweepInstrumentConfig) -> None:
        self.log = logging.getLogger("seqsweep")
        self.config = config
        self._hal = HAL(self.config.rig, name=self.config.name)
        self._status = "idle"
        self._error: str | None = None
        self._derived: DerivedScan | None = None
        self._scan_task: asyncio.Task[None] | None = None
        self._closing: asyncio.Task[None] | None = None  # the shutdown, once close() has been called
        # TODO: asyncio.Lock for job state, pause asyncio.Event

    # ==================== Lifecycle ====================

    async def open(self) -> None:
        """Open the rig. Raises ``StartupError`` if a device fails to build or fills the wrong role."""
        await self._hal.open()
        self._closing = None  # a reopened rig can be closed again
        try:
            await self._go_to_start_position()
        except BaseException:
            await asyncio.shield(self._hal.close())  # a rig that is not safe to use is not left open
            raise
        self.log.info("Rig open with devices: %s", sorted(self._hal.devices))
        defaults = self.config.default
        optics = defaults.optics
        self.log.info(
            "Optics: pixel size %.4f um, Image width %.1f um (chamber edge margin %g mm)",
            optics.pixel_size_um,
            optics.tdi_image_width_um,
            defaults.chamber_edge_margin_mm,
        )

    async def _go_to_start_position(self) -> None:
        """Bring the rig to its start position, XY at home and Z parked, whatever it was doing when switched on.

        A referenced Z is parked first, so XY never travels with Z near the sample, then XY is sent home. An
        unreferenced Z cannot be parked by position: if XY is away from home it is retracted by a relative step and XY
        is sent home. Then Z is referenced (which moves it to its reference mark, toward the sample; ``_reference_z``
        refuses unless XY is at home) and parked.
        """
        scan_controller, z_stage = self._hal.scan_controller, self._hal.z_stage
        limit = asyncio.timeout(self.config.rig.startup_timeout_s)
        try:  # the checks are inside too: a stage that is already moving must be stopped if the start fails
            # The devices time their own waits, but a call that never returns would hang the open before it reaches
            # the abort below, so the whole start has a limit too.
            async with limit:
                await self._check_xy_not_moving()
                referenced = await z_stage.read_is_referenced()
                await self._log_start_case(referenced)
                if referenced:
                    self.log.debug("Z is referenced; parking Z first, then home XY")
                    await self._park_z()
                    await self._home_xy()  # homing from home is harmless, so there is no check first
                else:
                    if not await scan_controller.read_is_home():
                        # The position is unknown, so Z cannot be parked: retract it by a relative step, then XY
                        # can home.
                        await self._retract_z()
                        await self._home_xy()
                    await self._reference_z()  # checks that XY is at home, right before Z moves toward the sample
                    await self._park_z()
        except BaseException as error:
            # Both stages, each attempted on its own and bounded by abort_timeout_s; a failing or hung abort is
            # logged and never replaces the failure that stopped the start.
            await asyncio.shield(self._abort_motion())
            if isinstance(error, TimeoutError) and limit.expired():  # not a device's own timeout, which says more
                raise TimeoutError(
                    f"the startup did not finish within {self.config.rig.startup_timeout_s:g} s"
                ) from error
            raise

    async def _check_xy_not_moving(self) -> None:
        if await self._hal.scan_controller.is_running.get():
            raise RuntimeError("the XY stage is still moving; stop it at home before opening the rig")

    async def _log_start_case(self, referenced: bool) -> None:
        """Log what state the rig is in before anything moves: Z referenced or not, XY at home or away."""
        scan_controller = self._hal.scan_controller
        try:
            async with asyncio.timeout(self.config.rig.abort_timeout_s):  # a read, like an abort, moves nothing
                at_home = await scan_controller.read_is_home()
                position, home = await scan_controller.position_mm.get(), await scan_controller.home_mm.get()
        except Exception as error:  # a diagnostic must never stop the open
            self.log.warning("Start case: could not read where XY is (%s)", error)
            return
        self.log.info(
            "Start case: Z %s, XY %s (XY at (%.3f, %.3f) mm, home (%.3f, %.3f) mm)",
            "referenced" if referenced else "not referenced",
            "at home" if at_home else "away from home",
            position.x,
            position.y,
            home.x,
            home.y,
        )

    async def _log_position(self, after: str) -> None:
        """Log where Z and XY are, for bring-up. A read that fails is logged, not raised: it must not stop the open."""
        try:
            async with asyncio.timeout(self.config.rig.abort_timeout_s):
                z_um = await self._hal.z_stage.position_um.get()
                xy = await self._hal.scan_controller.position_mm.get()
        except Exception as error:  # a diagnostic must never stop the open
            self.log.warning("After %s: could not read the position (%s)", after, error)
            return
        self.log.info("After %s: Z=%.1f um, XY=(%.3f, %.3f) mm", after, z_um, xy.x, xy.y)

    async def _home_xy(self) -> None:
        await self._hal.scan_controller.go_home()
        await self._hal.scan_controller.await_movement()
        await self._log_position("homing XY")

    async def _retract_z(self) -> None:
        """Move Z away from the sample by the whole travel. The stage stops at its end: no position is needed."""
        z_stage = self._hal.z_stage
        self.log.warning("Z is not referenced; retracting it by a relative move before XY travels")
        await z_stage.move_rel((await z_stage.limits_um.get()).max_um)
        await z_stage.await_movement()
        await self._log_position("retracting Z")

    async def _park_z(self) -> None:
        await self._hal.z_stage.park()
        await self._hal.z_stage.await_movement()
        await self._log_position("parking Z")

    async def _reference_z(self) -> None:
        """Reference Z. The move goes toward the sample, so it is refused unless XY is at home right now."""
        z_stage = self._hal.z_stage
        scan_controller = self._hal.scan_controller
        if not await scan_controller.read_is_home():
            position, home = await scan_controller.position_mm.get(), await scan_controller.home_mm.get()
            raise RuntimeError(
                f"the XY stage is not at home: it is at ({position.x:.3f}, {position.y:.3f}) mm, home is "
                f"({home.x:.3f}, {home.y:.3f}) mm, so Z cannot be referenced. Home it with the sample clear, "
                "then open the rig"
            )
        self.log.warning("Z is not referenced; XY is at home, referencing Z")
        started = time.monotonic()
        await z_stage.start_reference_move()
        await z_stage.await_referenced()
        self.log.info("Z referenced in %.1f s", time.monotonic() - started)
        await self._log_position("referencing Z")

    async def close(self) -> None:
        """Park Z, home XY, then close the rig; each step is attempted even if an earlier one failed."""
        if self._closing is None:
            # The first call takes the scan slot before any await: until the shutdown ends, a start or a stage move
            # sees a busy task and is refused, so nothing can race with the park, the home and the rig teardown.
            self._closing = self._scan_task = asyncio.create_task(self._shutdown(self._scan_task))
        await asyncio.shield(self._closing)  # a later call waits for the same shutdown and cannot cancel it

    async def _shutdown(self, scan: asyncio.Task[None] | None) -> None:
        if scan is not None:
            scan.cancel()
            await asyncio.gather(scan, return_exceptions=True)  # let it abort the stages first
        # TODO: bound the park and home with a timeout, and always attempt hal.close(), so a device whose thread is
        #       blocked (e.g. after an abort that timed out) cannot stall the shutdown. Needs a measured shutdown
        #       time and a way to close a stuck device.
        await self._safe_shutdown()
        # TODO: switch the lasers off before closing (the ACS controller already disables the laser output)
        await self._hal.close()

    async def _safe_shutdown(self) -> None:
        """Z all the way up first, then XY home: the sample must be clear before the XY stage moves."""
        try:
            z_stage = self._hal.z_stage
            await z_stage.park()
            await z_stage.await_movement()
        except Exception:
            self.log.exception("Parking Z before closing failed")
            return  # do not move XY if Z may still be down
        try:
            scan_controller = self._hal.scan_controller
            await scan_controller.go_home()
            await scan_controller.await_movement()
        except Exception:
            self.log.exception("Homing XY before closing failed")

    # ==================== Job API ====================

    async def start_acquisition(self, job: dict[str, Any] | None = None) -> None:
        """Start a scan in the background and return at once; poll ``check_job_status`` for progress.

        Replaces any paused or failed job. A ``resume_state`` in ``job`` starts from that pass.
        """
        scan_job = ScanJob.model_validate(job or {})
        z_limits = await self._hal.z_stage.limits_um.get()
        # Check after the read, which suspends: another start may have launched a scan, or close() begun or even
        # finished, meanwhile. Nothing suspends from here to create_task, so this check holds. _closing stays set
        # after the shutdown ends (until open()), when the scan slot is free again but the rig is closed.
        if self._closing is not None or (self._scan_task is not None and not self._scan_task.done()):
            raise RuntimeError("busy or closed: a scan or a shutdown is in progress, or the rig is closed")
        self._check_job(scan_job, z_limits)
        self._derived = self.derive_scan(self._pass_config(scan_job))
        self._log_derived(scan_job.name, self._derived)
        self._status, self._error = "running", None
        # Launch in the background
        self._scan_task = asyncio.create_task(self._run_passes(scan_job, self._derived))

    # ==================== Stage test API ====================

    def _check_stage_free(self) -> None:
        # TODO: the RuntimeError currently propagates to the RPC client and breaks it.
        # Return the error message in the RPC reply instead (or catch it client-side).
        if self._scan_task is not None and not self._scan_task.done():
            raise RuntimeError("the stage cannot be moved while busy: a scan or a shutdown is in progress")

    async def stage_move_abs(self, x_mm: float, y_mm: float) -> None:
        """Move the stage to an absolute (X, Y) position in mm; returns once the move has started."""
        self._check_stage_free()
        await self._hal.scan_controller.move_abs(x_mm, y_mm)

    async def stage_move_rel(self, dx_mm: float, dy_mm: float) -> None:
        """Move the stage by a relative (X, Y) step in mm; returns once the move has started."""
        self._check_stage_free()
        await self._hal.scan_controller.move_rel(dx_mm, dy_mm)

    async def stage_go_home(self) -> None:
        """Move the stage to its home position (home_mm); returns once the move has started."""
        self._check_stage_free()
        await self._hal.scan_controller.go_home()

    async def stage_await_movement(self) -> None:
        """Block until both axes have settled."""
        await self._hal.scan_controller.await_movement()

    async def z_move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        """Move Z to an absolute position in um; returns once the move has started.

        ``velocity_mm_s`` None: the current speed; a given one replaces it. Raises ``ValueError`` outside the Z limits.
        """
        self._check_stage_free()
        await self._hal.z_stage.move_abs(z_um, velocity_mm_s)

    async def z_park(self) -> None:
        """Move Z to its park position (retracted); returns once the move has started."""
        self._check_stage_free()
        await self._hal.z_stage.park()

    async def z_velocity(self) -> float:
        """The Z speed in mm/s, read from the stage now."""
        return await self._hal.z_stage.read_velocity()

    async def z_set_velocity(self, velocity_mm_s: float) -> float:
        """Set the Z speed of the following moves in mm/s; returns the speed the stage took (it may clamp it)."""
        self._check_stage_free()
        return await self._hal.z_stage.set_velocity(velocity_mm_s)

    async def stage_position(self) -> dict[str, float]:
        """The (X, Y) feedback position in mm, as ``{'x': ..., 'y': ...}``; cheap to poll."""
        return (await self._hal.scan_controller.position_mm.get()).model_dump()

    async def stage_status(self) -> dict[str, dict[str, bool | int]]:
        """Per-axis motor state and faults: ``{'x': {...}, 'y': {...}}``."""
        return (await self._hal.scan_controller.read_status()).model_dump()

    def _pass_config(self, job: ScanJob) -> ScanPassConfig:
        """The geometry every strip of the job runs, as the scan controller takes it."""
        return ScanPassConfig(
            scan_start_mm=job.scan_start_mm,
            scan_end_mm=job.scan_end_mm,
            scan_margin_mm=job.scan_margin_mm,
            line_rate_hz=job.line_rate_hz,
        )

    def derive_scan(self, pass_config: ScanPassConfig) -> DerivedScan:
        """Apply the optics to a pass: pixel size, speed, strip width and distances (travel = capture + 2 x margin)."""
        optics = self.config.default.optics
        capture_mm = abs(pass_config.scan_end_mm - pass_config.scan_start_mm)
        return DerivedScan(
            scan_axis=self.config.default.scan_axis,
            pixel_size_um=optics.pixel_size_um,
            scan_speed_mm_s=pass_config.line_rate_hz * optics.pixel_size_um / 1000,
            scan_margin_mm=pass_config.scan_margin_mm,
            tdi_image_width_um=optics.tdi_image_width_um,
            capture_mm=capture_mm,
            travel_mm=capture_mm + 2 * pass_config.scan_margin_mm,
            line_count=capture_mm * 1000 / optics.pixel_size_um,
        )

    def _log_derived(self, job_name: str, derived: DerivedScan) -> None:
        """Log the derived parameters, in the same units and order as the stage buffer prints them."""
        self.log.info(
            "Derived parameters for '%s':\n"
            "  Pixel Size (mm) = %g\n"
            "  Scan Velocity (mm/s) = %g\n"
            "  Lead distance before/after ROI (mm) = %g\n"
            "  Strip width (mm) = %g\n"
            "  Capture distance + margin (mm) = %g\n"
            "  Capture distance (mm) = %g\n"
            "  Calculated # Line Pulse = %g",
            job_name,
            derived.pixel_size_um / 1000,
            derived.scan_speed_mm_s,
            derived.scan_margin_mm,
            derived.tdi_image_width_um / 1000,
            derived.travel_mm,
            derived.capture_mm,
            derived.line_count,
        )

    # TODO: move to its own module, with derive_scan and _pass_config; it only reads the config, so it can be a function
    def _check_job(self, job: ScanJob, z_limits: ZLimits) -> None:
        """Raise ``ValueError`` if the job uses an unsupported pattern, names an unknown chamber, runs its strips
        into the next chamber, leaves the safe scan range or the Z stage limits, or exceeds the margin or line rate
        limits."""
        defaults = self.config.default
        if job.traversal is not ScanTraversal.SWEEP:
            raise ValueError(f"traversal '{job.traversal}' is not implemented yet; use 'sweep'")
        unknown = [chamber for chamber in job.chambers if chamber not in defaults.chambers_step_mm]
        if unknown:
            raise ValueError(
                f"chambers {unknown} are not in default.chambers_step_mm {sorted(defaults.chambers_step_mm)}"
            )
        strip_width_mm = defaults.optics.tdi_image_width_um / 1000
        for chamber in job.chambers:  # the strips of a chamber must end before the next chamber starts
            start_mm = defaults.chambers_step_mm[chamber]
            next_start_mm = min((s for s in defaults.chambers_step_mm.values() if s > start_mm), default=None)
            end_mm = start_mm + job.step_margin_mm + job.num_strips * strip_width_mm
            if next_start_mm is not None and end_mm > next_start_mm:
                fit = int((next_start_mm - start_mm - job.step_margin_mm) / strip_width_mm)
                raise ValueError(
                    f"chamber {chamber}: {job.num_strips} strips end at {end_mm:.3f} mm, past the next chamber's start "
                    f"{next_start_mm:g} mm; at most {max(fit, 0)} strips fit"
                )
        low_mm, high_mm = defaults.scan_safe_range_mm
        if job.scan_start_mm < low_mm or job.scan_end_mm > high_mm:
            raise ValueError(
                f"scan {job.scan_start_mm:g}..{job.scan_end_mm:g} mm is outside scan_safe_range_mm "
                f"[{low_mm:g}, {high_mm:g}]"
            )
        # The planes ascend from base_z_um, so only the first and the last can be out of range
        z_planes = job.z_positions_um
        outside = [z for z in (z_planes[0], z_planes[-1]) if not z_limits.min_um <= z <= z_limits.max_um]
        if outside:
            raise ValueError(
                f"Z planes {outside} um are outside the Z stage limits [{z_limits.min_um:g}, {z_limits.max_um:g}] um"
            )
        if job.scan_margin_mm > defaults.chamber_edge_margin_mm:
            raise ValueError(
                f"scan_margin_mm {job.scan_margin_mm:g} exceeds "
                f"chamber_edge_margin_mm {defaults.chamber_edge_margin_mm:g}"
            )
        if job.line_rate_hz > defaults.max_line_rate_hz:
            raise ValueError(
                f"line rate {job.line_rate_hz:g} Hz exceeds max_line_rate_hz {defaults.max_line_rate_hz:g}"
            )

    async def _run_passes(self, job: ScanJob, derived: DerivedScan) -> None:
        """Configure once, then per strip and Z plane: move XY to the strip start, Z to the plane, run one pass."""
        scan_controller = self._hal.scan_controller
        z_stage = self._hal.z_stage
        pass_config = self._pass_config(job)
        defaults = self.config.default
        scan_axis_is_x = derived.scan_axis == "x"
        try:
            move_velocity_mm_s = await scan_controller.move_velocity_mm_s.get()
            await scan_controller.configure(pass_config, derived)
            # Park Z first: it may have been left anywhere, and the XY stage must not move with the sample close
            self.log.info("Parking Z before the scan")
            await z_stage.park()
            await z_stage.await_movement()
            self.log.info("Homing before the scan")
            await scan_controller.go_home()
            await scan_controller.await_movement()
            for chamber in job.chambers:
                for strip in range(job.num_strips):
                    direction = strip_direction(job.traversal, strip)
                    step_mm = (
                        defaults.chambers_step_mm[chamber]
                        + job.step_margin_mm
                        + strip * derived.tdi_image_width_um / 1000
                    )
                    # One pass per Z plane: the stage ends each pass at the far end, so XY is re-positioned every time
                    # TODO: park Z and await it before every XY move below (between planes, strips and chambers).
                    # For now Z is parked only before and after the whole scan, and nothing tracks Z between strips.
                    # To be written when the Z scan with the Z topology is completed.
                    for plane, z_um in enumerate(job.z_positions_um):
                        # Go to the start of the lead-in, as the scan buffer's run_start: the margin sits before the
                        # imaged range, at X0 going forward and at X_end going reverse (snake)
                        if direction is ScanDirection.REVERSE:
                            start_mm = pass_config.scan_end_mm + pass_config.scan_margin_mm
                        else:
                            start_mm = pass_config.scan_start_mm - pass_config.scan_margin_mm
                        x_mm, y_mm = (start_mm, step_mm) if scan_axis_is_x else (step_mm, start_mm)
                        await scan_controller.move_abs(x_mm, y_mm, velocity_mm_s=move_velocity_mm_s)
                        await scan_controller.await_movement()
                        await z_stage.move_abs(z_um)
                        await z_stage.await_movement()  # includes the settle time
                        self.log.info(
                            "Moved to X=%.3f mm, Y=%.3f mm, Z=%.1f um (chamber %d, strip %d/%d, plane %d/%d)",
                            x_mm,
                            y_mm,
                            z_um,
                            chamber,
                            strip + 1,
                            job.num_strips,
                            plane + 1,
                            job.num_z_planes,
                        )
                        await scan_controller.run(direction)
                        await scan_controller.await_movement()
            # Z up before XY goes home: the sample must be clear when the XY stage moves
            self.log.info("Parking Z after the scan")
            await z_stage.park()
            await z_stage.await_movement()
            self.log.info("Homing after the scan")
            await scan_controller.go_home()
            await scan_controller.await_movement()
            self._status = "finished"
        except asyncio.CancelledError:
            await self._abort_motion()
            raise
        except Exception as e:
            self.log.exception("Scan failed")
            self._status, self._error = "failed", str(e)
            await self._abort_motion()  # the stages and the laser must not stay active after a failed job

    async def _abort_motion(self) -> None:
        """Abort the scan controller and the Z stage at once, waiting at most ``abort_timeout_s`` for them.

        Each is attempted even if the other fails or never answers, so a dead device cannot block the shutdown.
        On a timeout the unresponsive device may still be moving; that is logged, not raised.
        """
        try:
            async with asyncio.timeout(self.config.rig.abort_timeout_s):
                results = await asyncio.gather(
                    self._hal.scan_controller.abort(), self._hal.z_stage.abort(), return_exceptions=True
                )
        except TimeoutError:
            self.log.exception(
                "A device did not answer the abort within %g s; it may still be active", self.config.rig.abort_timeout_s
            )
            return
        for result in results:
            if isinstance(result, BaseException):
                self.log.error("Abort failed", exc_info=result)  # the traceback shows which device

    async def resume_run(self) -> None:
        """Continue a paused or failed job from its next pass."""
        # TODO: relaunch the stored job from resume_state.next_pass

    async def pause(self) -> None:
        """Ask the running scan to stop after the pass in progress; status turns ``paused`` once it has."""
        # TODO: set the pause event checked between passes

    async def reset(self) -> None:
        """Abort any scan (closing every gate), drop the job and return to ``idle``."""
        # TODO: cancel the scan task and abort the scan controller

    async def check_job_status(self) -> dict[str, Any]:
        """The job state and pass progress, as a ``ScanJobStatus`` dict."""
        status: dict[str, Any] = {"status": self._status, "error": self._error}
        if self._derived is not None:
            status["derived"] = self._derived.model_dump()
        return status

    async def get_job(self) -> dict[str, Any] | None:
        """The current job, with ``resume_state`` once paused or failed; ``None`` when idle or finished."""
        return None
