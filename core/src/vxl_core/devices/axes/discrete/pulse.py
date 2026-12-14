import time
from collections.abc import Mapping

from vxl_core.devices.axes.discrete.base import DiscreteAxis, DiscreteAxisState, SlotContent
from vxl_core.devices.signals.on_demand import OnDemandAO, OnDemandDO

_DEFAULT_ACTIVE_VOLTAGE = 5.0
_DEFAULT_INACTIVE_VOLTAGE = 0.0
_PULSE_DURATION_S = 0.05


class PulseDiscreteAxis(DiscreteAxis):
    """Select a slot with a software-timed pulse and command slot zero during construction.

    The generator needs an output named for each zero-based slot index, such as ``"0"`` and ``"1"``.
    Supply both pulse levels together to override the defaults (5 V and 0 V for analog, high and low for digital).

    Only the selected output is asserted during the pulse. Feedback covers the command only:
    ``state.target`` records the selection, ``state.slot`` stays unknown, and physical settling is unobserved.
    ``halt`` drives every slot output inactive. Disposing the axis resets its generator."""

    def __init__(
        self,
        device_id: str,
        *,
        generator: OnDemandAO | OnDemandDO,
        slots: Mapping[int | str, SlotContent],
        slot_count: int | None = None,
        active: bool | float | None = None,
        inactive: bool | float | None = None,
    ) -> None:
        super().__init__(device_id=device_id, slots=slots, slot_count=slot_count)
        self._generator = generator
        if (active is None) != (inactive is None):
            raise ValueError("active and inactive must be provided together or both omitted")

        if isinstance(generator, OnDemandAO):
            resolved_active = _DEFAULT_ACTIVE_VOLTAGE if active is None else active
            resolved_inactive = _DEFAULT_INACTIVE_VOLTAGE if inactive is None else inactive
            if isinstance(resolved_active, bool) or not isinstance(resolved_active, (int, float)):
                raise TypeError("active must be a numeric voltage for an OnDemandAO generator")
            if isinstance(resolved_inactive, bool) or not isinstance(resolved_inactive, (int, float)):
                raise TypeError("inactive must be a numeric voltage for an OnDemandAO generator")
            self._active: bool | float = float(resolved_active)
            self._inactive: bool | float = float(resolved_inactive)
            voltage_range = generator.voltage_range
            for name, level in (("active", self._active), ("inactive", self._inactive)):
                if not voltage_range.low <= level <= voltage_range.high:
                    raise ValueError(
                        f"{name} voltage {level}V is outside generator range "
                        f"[{voltage_range.low}, {voltage_range.high}]V"
                    )
            available = set(generator.ports)
        elif isinstance(generator, OnDemandDO):
            resolved_active = True if active is None else active
            resolved_inactive = False if inactive is None else inactive
            if not isinstance(resolved_active, bool):
                raise TypeError("active must be bool for an OnDemandDO generator")
            if not isinstance(resolved_inactive, bool):
                raise TypeError("inactive must be bool for an OnDemandDO generator")
            self._active = resolved_active
            self._inactive = resolved_inactive
            available = set(generator.lines)
        else:
            raise TypeError(f"generator must be OnDemandAO or OnDemandDO, got {type(generator).__name__}")

        if self._active == self._inactive:
            raise ValueError("active and inactive must differ")

        missing = [i for i in range(self.slot_count) if str(i) not in available]
        if missing:
            raise ValueError(f"{generator.id} has no output for slot(s) {missing}; outputs: {sorted(available)}")

        self._target: int | None = None
        self._is_moving = False
        self.move_to_slot(0)

    @property
    def state(self) -> DiscreteAxisState:
        return self._state_at(None, target=self._target, is_moving=self._is_moving)

    def move_to_slot(self, slot: int, *, wait: bool = False, timeout_s: float | None = None) -> None:
        del wait, timeout_s  # the pulse is synchronous and fixed-duration; nothing to wait on
        if not (0 <= slot < self.slot_count):
            raise ValueError(f"Invalid slot {slot}; valid range is 0..{self.slot_count - 1}")

        self._is_moving = True
        try:
            self._set_levels(slot)
            self._target = slot
            time.sleep(_PULSE_DURATION_S)
            self._set_levels(None)
        finally:
            self._is_moving = False

    def home(self, *, wait: bool = False, timeout_s: float | None = None) -> None:
        self.move_to_slot(0, wait=wait, timeout_s=timeout_s)

    def halt(self) -> None:
        try:
            self._set_levels(None)
        finally:
            self._is_moving = False

    def _set_levels(self, active_slot: int | None) -> None:
        if isinstance(self._generator, OnDemandAO):
            levels = {str(i): float(self._inactive) for i in range(self.slot_count)}
            if active_slot is not None:
                levels[str(active_slot)] = float(self._active)
            self._generator.set_voltages(levels)
        else:
            states = {str(i): bool(self._inactive) for i in range(self.slot_count)}
            if active_slot is not None:
                states[str(active_slot)] = bool(self._active)
            self._generator.set_states(states)

    def dispose(self) -> None:
        """Reset the owned generator and release its resources."""
        try:
            self._generator.reset()
        finally:
            self._is_moving = False

    def await_movement(self, timeout_s: float | None = None) -> None:
        start = time.monotonic()
        while self._is_moving:
            if timeout_s is not None and (time.monotonic() - start) >= timeout_s:
                raise TimeoutError("Movement did not complete within timeout")
            time.sleep(0.01)
