"""Simulated ACS scan controller: same API as the real controller, no hardware."""

import time

from seqsweep.job_model import DerivedScan, ScanDirection, ScanPassConfig

from .base import AxisStatus, ScanController, StageStatus, XYPosition


class SimulatedScanController(ScanController):
    """Timer-only scan controller: a pass lasts ``time_scale`` seconds.

    Moves are instant: the stage position is tracked so the stage test calls give sensible answers,
    but there is no travel time and no limit check.
    """

    def __init__(
        self,
        device_id: str,
        *,
        move_velocity_mm_s: float,
        motion_timeout_s: float = 60.0,
        time_scale: float = 1.0,
        home_mm: tuple[float, float] = (0.0, 0.0),
        home_tolerance_mm: float = 0.1,
    ) -> None:
        super().__init__(device_id, move_velocity_mm_s=move_velocity_mm_s, motion_timeout_s=motion_timeout_s)
        self._time_scale = time_scale
        self._home_mm = home_mm
        self._home_tolerance_mm = home_tolerance_mm
        self._x_mm, self._y_mm = home_mm
        self._pass: tuple[ScanPassConfig, DerivedScan] | None = None

    @property
    def home_mm(self) -> XYPosition:
        return XYPosition(x=self._home_mm[0], y=self._home_mm[1])

    @property
    def home_tolerance_mm(self) -> float:
        return self._home_tolerance_mm

    @property
    def is_running(self) -> bool:
        return False  # run() blocks for the whole simulated pass, so nothing runs in the background

    def move_abs(self, x_mm: float, y_mm: float, velocity_mm_s: float | None = None) -> None:
        if velocity_mm_s is not None and velocity_mm_s <= 0:
            raise ValueError("velocity_mm_s must be positive")
        self._x_mm, self._y_mm = x_mm, y_mm

    def move_rel(self, dx_mm: float, dy_mm: float) -> None:
        self.move_abs(self._x_mm + dx_mm, self._y_mm + dy_mm)

    def go_home(self) -> None:
        self._x_mm, self._y_mm = self._home_mm

    @property
    def position_mm(self) -> XYPosition:
        return XYPosition(x=self._x_mm, y=self._y_mm)

    def read_status(self) -> StageStatus:
        axis = AxisStatus(enabled=True, in_position=True, moving=False, accelerating=False, fault=0, motor_error=0)
        return StageStatus(x=axis, y=axis)

    def configure(self, config: ScanPassConfig, derived: DerivedScan) -> None:
        self._pass = (config, derived)

    def run(self, direction: ScanDirection) -> None:
        if self._pass is None:
            raise RuntimeError("configure() must be called before run()")
        time.sleep(self._time_scale)
        config, derived = self._pass
        # Like the real buffer: the pass ends at the far end of the lead-out; the step axis stays where it is
        if direction is ScanDirection.REVERSE:
            end_mm = config.scan_start_mm - derived.scan_margin_mm
        else:
            end_mm = config.scan_end_mm + derived.scan_margin_mm
        if derived.scan_axis == "x":
            self._x_mm = end_mm
        else:
            self._y_mm = end_mm

    def abort(self) -> None:
        # TODO: clear the timer
        pass
