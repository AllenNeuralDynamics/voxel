"""Simulated Z stage: same API as the real stage, no hardware."""

from .base import ZStage


class SimulatedZStage(ZStage):
    """Moves are instant: the position is tracked, and the limit check is the same as the real stage."""

    def __init__(
        self,
        device_id: str,
        *,
        limits_um: tuple[float, float],
        park_um: float,
        settle_s: float,
        motion_timeout_s: float,
        initial_velocity_mm_s: float,
        referenced: bool = True,
    ) -> None:
        super().__init__(
            device_id,
            limits_um=limits_um,
            park_um=park_um,
            settle_s=settle_s,
            motion_timeout_s=motion_timeout_s,
            initial_velocity_mm_s=initial_velocity_mm_s,
        )
        self._velocity_mm_s = initial_velocity_mm_s
        self._referenced = referenced
        self._z_um = park_um  # the real stage is parked when the rig is switched on

    @property
    def position_um(self) -> float:
        return self._z_um

    def read_is_moving(self) -> bool:
        return False

    def read_velocity(self) -> float:
        return self._velocity_mm_s

    def read_is_referenced(self) -> bool:
        return self._referenced

    def start_reference_move(self) -> None:
        self._referenced = True

    def set_velocity(self, velocity_mm_s: float) -> float:
        self._check_velocity(velocity_mm_s)
        self._velocity_mm_s = velocity_mm_s
        return velocity_mm_s

    def move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        self._check_referenced()
        self._check_in_limits(z_um)
        self._check_velocity(velocity_mm_s)
        if velocity_mm_s is not None:
            self._velocity_mm_s = velocity_mm_s
        self._z_um = z_um

    def move_rel(self, dz_um: float, velocity_mm_s: float | None = None) -> None:
        self._check_relative(dz_um)
        self._check_velocity(velocity_mm_s)
        if velocity_mm_s is not None:
            self._velocity_mm_s = velocity_mm_s
        self._z_um += dz_um

    def abort(self) -> None:
        pass
