"""PI Z stage driver for the BARSeq rig (PI C-414, USB), through the vendor ``pipython`` library.

PI works in mm and mm/s; this driver takes and gives um, so every position is converted here. Implemented so far:
connect, startup (axis check, servo, speed, on-target tolerance), referencing, move, position, abort, close.

The startup follows the example script ``examples/basler_zstack.py``, which has run on this stage.
"""

import logging
import math
import time
from collections.abc import Callable
from types import ModuleType
from typing import Any

from .base import ZStage
from .pi_model import PiZStageConfig

UM_PER_MM = 1000.0
_VENDOR_LOGGER = "PIlogger"  # pipython's logger: at DEBUG it logs every command and reply, twice per read (read + ERR?)
_SERVO_SETTLE_S = 0.5  # pause after the servo is switched on; from the example script
# Controller parameter IDs (SPA), from the C-414 manual. Miki's example script uses 0x49 and 0x07, which this
# controller does not know (error 54).
_REFERENCE_VELOCITY_PARAM = 0x07030300  # Velocity For Reference Move
_ON_TARGET_TOLERANCE_PARAM = 0x07000900  # On Target Tolerance (half-width of the band)
# SPA needs command level 1 on this controller (error 60 at level 0). The password is PI's usual one for level 1.
_ADVANCED_LEVEL = 1
_ADVANCED_LEVEL_PASSWORD = "advanced"  # noqa: S105 (PI's published password for level 1, not a secret)
_BASIC_LEVEL = 0


class PiZStage(ZStage):
    """The real PI Z stage.

    The connection keyword arguments after ``motion_timeout_s`` are the ``PiZStageConfig`` fields.

    ``self._dev`` is pipython's ``GCSDevice``; its methods are PI's GCS commands, where a leading ``q`` asks and the
    others tell. The ones used here (positions in mm, speeds in mm/s)::

        ConnectUSB(serialnum)         open the controller with this USB serial number
        CloseConnection()             close it
        axes                          the controller's axis names
        qFRF(axis) / FRF(axis)        is the axis referenced? / start the reference move to its reference mark
        qSVO(axis) / SVO(axis, on)    is the servo (closed-loop control) on? / switch it
        VEL({axis: speed})            set the speed of the next moves; it stays until set again
        qVEL(axis)                    the speed the controller holds
        MOV(axis, position)           start a move to an absolute position; returns at once
        MVR(axis, step)               start a move by a step from where the stage is; returns at once
        qPOS(axis)                    the position
        qONT(axis)                    is the axis on target? False while it is still moving
        HLT(axis, noraise=True)       stop the axis smoothly; noraise: do not raise "error 10, stopped by command"
        CCL(level, password)          set the command level (a parameter write needs level 1)
        SPA(axis, id, value)          write a controller parameter (on-target tolerance, reference speed)
        qSPA(axis, id)                read a controller parameter back
    """

    def __init__(
        self,
        device_id: str,
        *,
        limits_um: tuple[float, float],
        park_um: float,
        settle_s: float,
        motion_timeout_s: float,
        initial_velocity_mm_s: float,
        **config: object,
    ) -> None:
        super().__init__(
            device_id,
            limits_um=limits_um,
            park_um=park_um,
            settle_s=settle_s,
            motion_timeout_s=motion_timeout_s,
            initial_velocity_mm_s=initial_velocity_mm_s,
        )
        self._initial_velocity_mm_s = initial_velocity_mm_s
        self._config = PiZStageConfig.model_validate(config)
        self._axis = self._config.axis
        self._closed = False
        self._pi = self._import_library()
        logging.getLogger(_VENDOR_LOGGER).setLevel(logging.INFO)  # the position streams would flood the log
        self._dev = self._pi.GCSDevice(self._config.controller)
        self._dev.ConnectUSB(serialnum=self._config.serial)

        try:
            self._start_up()
        except Exception:
            self._dev.CloseConnection()  # a failed start must not leave the controller open
            raise

    def _start_up(self) -> None:
        """Check the axis and switch the servo on; the stage does not move, referenced or not.

        Referencing moves the stage to its reference mark, so it is a separate action, ``start_reference_move``, that
        ``SeqSweep.open()`` starts once the XY stage is at home.
        """
        axes = self._dev.axes  # the axis names the controller reports
        if self._axis not in axes:
            raise ValueError(f"axis {self._axis!r} is not on the controller (it has {', '.join(axes)})")
        if not self._read(self._dev.qSVO):  # servo off: the stage is not under position control
            self._dev.SVO(self._axis, True)
            time.sleep(_SERVO_SETTLE_S)
        # The band must be wider than the stage's hover (a few nm), or a move never reports its end.
        # TODO: double-check this parameter write on the rig. When it was worked on it did not work and the Z stage got
        #       stuck. Check that _ON_TARGET_TOLERANCE_PARAM (0x07000900) is right for the C-414, that the unit is mm,
        #       and that the write (it needs command level 1) leaves the stage able to move.
        # self._write_parameter(_ON_TARGET_TOLERANCE_PARAM, self._config.on_target_tolerance_mm)  # off until checked
        self._start_at_speed(self._initial_velocity_mm_s)

    def _start_at_speed(self, velocity_mm_s: float) -> None:
        """Set the starting speed and check that the controller took it (it clamps a speed above its maximum)."""
        actual = self.set_velocity(velocity_mm_s)
        if not math.isclose(actual, velocity_mm_s, rel_tol=1e-6):
            raise RuntimeError(f"the controller did not accept the speed {velocity_mm_s:g} mm/s: it reports {actual:g}")

    def read_is_referenced(self) -> bool:
        return self._read(self._dev.qFRF)  # True once the controller knows where the stage is

    def start_reference_move(self) -> None:
        self.log.warning("Z axis %s: starting the reference move; the stage moves to its reference mark", self._axis)
        # The speed is written and checked before the move, so the stage never runs at an unknown speed.
        self._write_parameter(_REFERENCE_VELOCITY_PARAM, self._config.reference_velocity_mm_s)
        self._dev.FRF(self._axis)  # starts the move and returns at once; the caller polls read_is_referenced

    def _write_parameter(self, parameter: int, value: float) -> None:
        """Write a controller parameter: raise the command level for the write, always drop it, then read it back."""
        self._dev.CCL(_ADVANCED_LEVEL, _ADVANCED_LEVEL_PASSWORD)
        try:
            self._dev.SPA(self._axis, parameter, value)
        finally:
            self._dev.CCL(_BASIC_LEVEL, "")  # the level is not left raised, even if the write failed
        stored = self._dev.qSPA(self._axis, parameter)[self._axis][parameter]  # a read needs no higher level
        if not math.isclose(stored, value, rel_tol=1e-6):
            raise RuntimeError(
                f"the controller did not take parameter {parameter:#x}: wrote {value:g}, it holds {stored:g}"
            )

    @staticmethod
    def _import_library() -> ModuleType:
        try:
            import pipython  # noqa: PLC0415 (lazy: the vendor library is optional)
        except ImportError as e:
            raise ImportError("pipython is not installed. Install it with: pip install pipython") from e
        return pipython

    def _read(self, getter: Callable[[str], dict[str, Any]]) -> Any:  # a float or a bool, by getter
        """Read a pipython getter for our one axis.

        pipython (GCS 2.0) answers ``{axis: value}``, keyed by the argument we pass, so for axis "1":
        ``qPOS("1")`` returns ``{"1": 7.0}`` (mm) and ``qONT("1")`` returns ``{"1": True}`` (on target).
        """
        return getter(self._axis)[self._axis]

    @property
    def position_um(self) -> float:
        return self._read(self._dev.qPOS) * UM_PER_MM  # qPOS answers in mm

    def read_is_moving(self) -> bool:
        return not self._read(self._dev.qONT)  # qONT: True once the axis is on target

    def read_velocity(self) -> float:
        return self._read(self._dev.qVEL)  # asked of the controller: it clamps what it is given

    def set_velocity(self, velocity_mm_s: float) -> float:
        self._check_velocity(velocity_mm_s)
        self._dev.VEL({self._axis: velocity_mm_s})  # stays in force for every later move
        return self.read_velocity()  # what the controller took

    def move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        self._check_referenced()
        self._check_in_limits(z_um)
        self._check_velocity(velocity_mm_s)
        if velocity_mm_s is not None:
            self.set_velocity(velocity_mm_s)
        self._dev.MOV(self._axis, z_um / UM_PER_MM)  # absolute position in mm; the caller waits for read_is_moving

    def move_rel(self, dz_um: float, velocity_mm_s: float | None = None) -> None:
        self._check_relative(dz_um)
        self._check_velocity(velocity_mm_s)
        if velocity_mm_s is not None:
            self.set_velocity(velocity_mm_s)
        self._dev.MVR(self._axis, dz_um / UM_PER_MM)  # a step in mm; the caller waits for read_is_moving

    def abort(self) -> None:
        if self._closed:  # the connection is closed: there is nothing to halt
            return
        # A halt makes the controller answer "error 10, stopped by command"; pipython raises it unless told not to.
        # Any other error still raises.
        self._dev.HLT(self._axis, noraise=True)
        self.log.debug("Abort command issued to the Z stage")

    def dispose(self) -> None:
        """Close the connection. The stage stays where it is, servo on; ``SeqSweep.close()`` parks Z before this."""
        if self._closed:
            return
        self._closed = True
        self._dev.CloseConnection()
