"""PI Z stage driver for the BARSeq rig (PI C-414, USB), through the vendor ``pipython`` library.

PI works in mm and mm/s; this driver takes and gives um, so every position is converted here. Implemented so far:
connect, startup (axis check, servo, referencing, on-target tolerance), move, position, the moving flag, abort, close.

The startup follows the example script ``examples/basler_zstack.py``, which has run on this stage.
"""

import math
import time
from collections.abc import Callable
from types import ModuleType
from typing import Any

from .base import ZStage
from .pi_model import PiZStageConfig

UM_PER_MM = 1000.0
_SERVO_SETTLE_S = 0.5  # pause after the servo is switched on; from the example script
# Controller parameter IDs (SPA), kept the same as Miki's example script, which has run on this stage.
# The C-414 manual lists other IDs: 0x07030300 reference velocity, 0x07000900 on-target tolerance (half-width).
_REFERENCE_VELOCITY_PARAM = 0x49
_ON_TARGET_TOLERANCE_PARAM = 0x07


class PiZStage(ZStage):
    """The real PI Z stage.

    The connection keyword arguments after ``motion_timeout_s`` are the ``PiZStageConfig`` fields.

    ``self._dev`` is pipython's ``GCSDevice``; its methods are PI's GCS commands, where a leading ``q`` asks and the
    others tell. The ones used here (positions in mm, speeds in mm/s)::

        ConnectUSB(serialnum)         open the controller with this USB serial number
        CloseConnection()             close it
        axes                          the controller's axis names
        qFRF(axis) / FRF(axis)        is the axis referenced? / reference it: move to its reference mark
        qSVO(axis) / SVO(axis, on)    is the servo (closed-loop control) on? / switch it
        VEL({axis: speed})            set the speed of the next moves; it stays until set again
        qVEL(axis)                    the speed the controller holds
        MOV(axis, position)           start a move to an absolute position; returns at once
        qPOS(axis)                    the position
        qONT(axis)                    is the axis on target? False while it is still moving
        HLT(axis, noraise=True)       stop the axis smoothly; noraise: do not raise "error 10, stopped by command"
        SPA(axis, id, value)          write a controller parameter (on-target tolerance, reference speed)
        pitools.waitontarget(dev, axis, timeout)  wait, blocking, until the axis is on target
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
        self._dev = self._pi.GCSDevice(self._config.controller)
        self._dev.ConnectUSB(serialnum=self._config.serial)
        try:
            self._start_up()
        except Exception:
            self._dev.CloseConnection()  # a failed start must not leave the controller open
            raise

    def _start_up(self) -> None:
        """Check the axis, switch the servo on and, if the config allows, reference the axis.

        An unreferenced axis is refused before anything is switched: referencing moves the stage to its reference mark.
        """
        axes = self._dev.axes  # the axis names the controller reports
        if self._axis not in axes:
            raise ValueError(f"axis {self._axis!r} is not on the controller (it has {', '.join(axes)})")
        is_referenced = self._read(self._dev.qFRF)  # True once the controller knows where the stage is
        if not is_referenced and not self._config.reference_on_open:
            raise RuntimeError(
                f"Z axis {self._axis!r} is not referenced. Reference it with the sample clear, or set "
                "reference_on_open: true to let the stage move to its reference mark"
            )
        if not self._read(self._dev.qSVO):  # servo off: the stage is not under position control
            self._dev.SVO(self._axis, True)
            time.sleep(_SERVO_SETTLE_S)
        if not is_referenced:
            self._reference()
        self._dev.SPA(self._axis, _ON_TARGET_TOLERANCE_PARAM, self._config.on_target_tolerance_mm)
        self._start_at_speed(self._initial_velocity_mm_s)

    def _start_at_speed(self, velocity_mm_s: float) -> None:
        """Set the starting speed and check that the controller took it (it clamps a speed above its maximum)."""
        self.set_velocity(velocity_mm_s)
        actual = self.velocity_mm_s
        if not math.isclose(actual, velocity_mm_s, rel_tol=1e-6):
            raise RuntimeError(f"the controller did not accept the speed {velocity_mm_s:g} mm/s: it reports {actual:g}")

    def _reference(self) -> None:
        self.log.warning("Z axis %s is not referenced: referencing moves the stage to its reference mark", self._axis)
        self._dev.SPA(self._axis, _REFERENCE_VELOCITY_PARAM, self._config.reference_velocity_mm_s)
        self._dev.FRF(self._axis)  # starts the reference move and returns at once
        # Blocks until the axis is on target or the timeout ends (pipython raises); fine while the stage is opening
        self._pi.pitools.waitontarget(self._dev, self._axis, timeout=self._motion_timeout_s)
        if not self._read(self._dev.qFRF):  # the wait says the move ended, not that it worked
            raise RuntimeError(f"referencing did not finish: Z axis {self._axis!r} is still not referenced")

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

    @property
    def is_moving(self) -> bool:
        return not self._read(self._dev.qONT)  # qONT: True once the axis is on target

    @property
    def velocity_mm_s(self) -> float:
        return self._read(self._dev.qVEL)  # asked of the controller: it clamps what it is given

    def set_velocity(self, velocity_mm_s: float) -> None:
        self._check_velocity(velocity_mm_s)
        self._dev.VEL({self._axis: velocity_mm_s})  # stays in force for every later move

    def move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        self._check_in_limits(z_um)
        self._check_velocity(velocity_mm_s)
        if velocity_mm_s is not None:
            self.set_velocity(velocity_mm_s)
        self._dev.MOV(self._axis, z_um / UM_PER_MM)  # absolute position in mm; the caller waits for is_moving

    def abort(self) -> None:
        if self._closed:  # the connection is closed: there is nothing to halt
            return
        # A halt makes the controller answer "error 10, stopped by command"; pipython raises it unless told not to.
        # Any other error still raises.
        self._dev.HLT(self._axis, noraise=True)

    def dispose(self) -> None:
        """Close the connection. The stage stays where it is, servo on; ``SeqSweep.close()`` parks Z before this."""
        if self._closed:
            return
        self._closed = True
        self._dev.CloseConnection()
