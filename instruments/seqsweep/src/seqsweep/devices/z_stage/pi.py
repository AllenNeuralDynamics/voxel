"""PI Z stage driver for the BARSeq rig (PI C-414, USB), through the vendor ``pipython`` library.

PI works in mm and mm/s; this driver takes and gives um, so every position is converted here. Implemented so far:
connect, startup (axis check, servo, referencing), move, position and the moving flag. Still to come: abort and close.
"""

import time
from collections.abc import Callable
from types import ModuleType
from typing import Any

from .base import ZStage
from .pi_model import PiZStageConfig

UM_PER_MM = 1000.0
_POLL_S = 0.1  # how often to ask whether the reference move has ended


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
        VEL({axis: speed})            set the speed of the next moves
        MOV(axis, position)           start a move to an absolute position; returns at once
        qPOS(axis)                    the position
        qONT(axis)                    is the axis on target? False while it is still moving
    """

    def __init__(
        self,
        device_id: str,
        *,
        limits_um: tuple[float, float],
        park_um: float,
        settle_s: float,
        motion_timeout_s: float,
        **config: object,
    ) -> None:
        super().__init__(
            device_id, limits_um=limits_um, park_um=park_um, settle_s=settle_s, motion_timeout_s=motion_timeout_s
        )
        self._config = PiZStageConfig.model_validate(config)
        self._axis = self._config.axis
        self._dev = self._import_library().GCSDevice(self._config.controller)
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
        referenced = self._read(self._dev.qFRF)  # True once the controller knows where the stage is
        if not referenced and not self._config.reference_on_open:
            raise RuntimeError(
                f"Z axis {self._axis!r} is not referenced. Reference it with the sample clear, or set "
                "reference_on_open: true to let the stage move to its reference mark"
            )
        if not self._read(self._dev.qSVO):  # servo off: the stage is not under position control
            self._dev.SVO(self._axis, True)
        if not referenced:
            self._reference()

    def _reference(self) -> None:
        self.log.warning("Z axis %s is not referenced: referencing moves the stage to its reference mark", self._axis)
        self._dev.FRF(self._axis)  # starts the reference move and returns at once
        deadline = time.monotonic() + self._motion_timeout_s
        while not self._read(self._dev.qFRF):  # becomes True when the reference move has ended
            if time.monotonic() > deadline:
                raise TimeoutError(f"referencing did not end within {self._motion_timeout_s:g} s")
            time.sleep(_POLL_S)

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

    def move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        self._check_in_limits(z_um)
        self._check_velocity(velocity_mm_s)
        if velocity_mm_s is not None:
            self._dev.VEL({self._axis: velocity_mm_s})  # stays in force for later moves that give no speed
        self._dev.MOV(self._axis, z_um / UM_PER_MM)  # absolute position in mm; the caller waits for is_moving

    def abort(self) -> None:
        raise NotImplementedError("PiZStage.abort is not written yet")  # fail loudly rather than not stop the stage
