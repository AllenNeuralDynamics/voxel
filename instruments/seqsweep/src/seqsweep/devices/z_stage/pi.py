"""PI Z stage driver for the BARSeq rig (PI C-414, USB), through the vendor ``pipython`` library.

PI works in mm and mm/s; this driver takes and gives um, so every position is converted here. Implemented so far:
connect, move, position and the moving flag. Still to come: startup (servo, referencing), abort and close.
"""

from collections.abc import Callable
from types import ModuleType
from typing import Any

from .base import ZStage
from .pi_model import PiZStageConfig

UM_PER_MM = 1000.0


class PiZStage(ZStage):
    """The real PI Z stage.

    The connection keyword arguments after ``motion_timeout_s`` are the ``PiZStageConfig`` fields.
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
            self._dev.VEL({self._axis: velocity_mm_s})
        self._dev.MOV(self._axis, z_um / UM_PER_MM)

    def abort(self) -> None:
        raise NotImplementedError("PiZStage.abort is not written yet")  # fail loudly rather than not stop the stage
