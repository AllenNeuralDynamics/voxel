"""Z stage: positions the sample plane for each Z-stack plane.

On the BARSeq rig this is the PI C-414 Z stage. Z is in um, with 0 toward the sample and larger values retracting.
Z only moves between passes, never during one.

Abstract contract: a subclass must implement every abstract method below or it cannot be built.
"""

import logging
import math
from abc import ABC, abstractmethod

from pydantic import BaseModel
from rigup.device import Device
from rigup.interface import action, fact, failsafe, query, stream


class ZLimits(BaseModel, frozen=True):
    """The Z range a move may target, in um."""

    min_um: float
    max_um: float


class ZStage(Device, ABC, kind="z_stage"):
    """Vendor-neutral Z stage with a safe range.

    ``ABC`` is listed explicitly: rigup's ``Device`` is a plain class, so without it
    ``@abstractmethod`` is not enforced.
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
    ) -> None:
        super().__init__(device_id)
        low_um, high_um = limits_um
        if not (math.isfinite(low_um) and math.isfinite(high_um)):
            raise ValueError("limits_um must be finite")  # an infinite limit would protect nothing
        if low_um >= high_um:
            raise ValueError("limits_um must be [min, max]")
        if not low_um <= park_um <= high_um:
            raise ValueError(f"park_um {park_um:g} is outside limits_um [{low_um:g}, {high_um:g}]")
        if not 0 <= settle_s < math.inf:  # also rejects NaN, which passes every ordinary comparison
            raise ValueError("settle_s must not be negative and must be finite")
        if not 0 < motion_timeout_s < math.inf:  # a NaN or infinite timeout would never expire on a stuck stage
            raise ValueError("motion_timeout_s must be positive and finite")
        self._check_velocity(initial_velocity_mm_s)  # the speed the stage starts at; a subclass applies it
        self.log = logging.getLogger(__name__ + "." + self.__class__.__name__)
        self._limits = ZLimits(min_um=low_um, max_um=high_um)
        self._park_um = park_um
        self._settle_s = settle_s
        self._motion_timeout_s = motion_timeout_s

    @property
    @fact(label="Z limits", desc="Range a move may target: the safe minimum to the travel maximum", units="um")
    def limits_um(self) -> ZLimits:
        return self._limits

    @property
    @fact(label="Park position", desc="Retracted position the stage returns to before closing", units="um")
    def park_um(self) -> float:
        return self._park_um

    @property
    @fact(label="Settle time", desc="Wait after a move reaches its target before imaging", units="s")
    def settle_s(self) -> float:
        return self._settle_s

    @property
    @fact(label="Motion timeout", desc="Give up waiting for a move to end after this many seconds", units="s")
    def motion_timeout_s(self) -> float:
        return self._motion_timeout_s

    def _check_in_limits(self, z_um: float) -> None:
        """Raise ``ValueError`` if ``z_um`` is outside ``limits_um``; subclasses call it before every move."""
        if not self._limits.min_um <= z_um <= self._limits.max_um:
            raise ValueError(f"Z {z_um:g} um is outside the limits [{self._limits.min_um:g}, {self._limits.max_um:g}]")

    def _check_referenced(self) -> None:
        """Raise ``RuntimeError`` while unreferenced; subclasses call it before every move."""
        if not self.read_is_referenced():
            raise RuntimeError("Z is not referenced: reference it first (with the XY stage at home)")

    def _check_relative(self, dz_um: float) -> None:
        """Raise ``ValueError`` for a relative step that is not a number or is longer than the travel.

        A referenced stage also has to end inside ``limits_um``. An unreferenced stage does not know where it is, so
        no limit can be checked: the length bound is all that stops a step.
        """
        if not math.isfinite(dz_um) or abs(dz_um) > self._limits.max_um:
            raise ValueError(f"a relative move must be a number no longer than the travel {self._limits.max_um:g} um")
        if self.read_is_referenced():
            self._check_in_limits(self.position_um + dz_um)

    @staticmethod
    def _check_velocity(velocity_mm_s: float | None) -> None:
        """Raise ``ValueError`` if a given speed is not positive and finite; subclasses call it before every move."""
        if velocity_mm_s is not None and not 0 < velocity_mm_s < math.inf:  # also rejects NaN
            raise ValueError(f"velocity_mm_s must be positive and finite, got {velocity_mm_s:g}")

    @property
    @abstractmethod
    @stream("normal", label="Position", desc="Feedback position", units="um")
    def position_um(self) -> float:
        """Current Z feedback position."""

    @query(label="Read Moving", desc="Whether the stage is still travelling to its target")
    @abstractmethod
    def read_is_moving(self) -> bool:
        """True until the stage is on target. Read on each call, not streamed."""

    @query(label="Read Referenced", desc="Whether the stage knows its absolute position; moves need it")
    @abstractmethod
    def read_is_referenced(self) -> bool:
        """True once the stage has been referenced; an unreferenced stage refuses every move. Read on each call."""

    @action(label="Start Reference Move", desc="Start the move to the reference mark; only with XY at home")
    @abstractmethod
    def start_reference_move(self) -> None:
        """Start the reference move and return at once; poll ``read_is_referenced``.

        The stage moves to its reference mark, which may be toward the sample. Nothing here checks that the XY stage is
        clear: only ``SeqSweep.open()`` calls this, after checking that XY is at home.
        """

    @query(label="Read Speed", desc="Speed of the moves that give none, in mm/s")
    @abstractmethod
    def read_velocity(self) -> float:
        """The stage's current speed, read on each call: it stays in force until it is changed."""

    @action(label="Set Speed", desc="Set the speed of the following moves, in mm/s; returns the speed the stage took")
    @abstractmethod
    def set_velocity(self, velocity_mm_s: float) -> float:
        """Change the current speed and return the speed the stage took (a controller may clamp it).

        Raises ``ValueError`` for a speed that is not positive and finite.
        """

    @action(label="Move To", desc="Move to an absolute Z in um; returns once the move has started")
    @abstractmethod
    def move_abs(self, z_um: float, velocity_mm_s: float | None = None) -> None:
        """Start the move at ``velocity_mm_s`` (``None``: the current speed).

        A given speed is the same as ``set_velocity`` before the move: it stays the current speed afterwards.
        Raises ``ValueError`` outside ``limits_um`` or for a speed that is not positive.
        """

    @action(label="Move By", desc="Move by a relative Z step in um (+ is away from the sample); returns at once")
    @abstractmethod
    def move_rel(self, dz_um: float, velocity_mm_s: float | None = None) -> None:
        """Start a move by ``dz_um`` from where the stage is, at ``velocity_mm_s`` (``None``: the current speed).

        Allowed while the stage is not referenced, which is how it is retracted without knowing its position: then only
        the length of the step is checked. A referenced stage must also end inside ``limits_um``.
        Raises ``ValueError`` for a step that is too long, a speed that is not positive, or a target outside the limits.
        """

    @action(label="Park", desc="Move to the park position; returns once the move has started")
    def park(self) -> None:
        """Start the move to ``park_um``."""
        self.move_abs(self._park_um)

    @failsafe(label="Abort", desc="Stop the stage where it is")
    @abstractmethod
    def abort(self) -> None:
        """Halt motion; must be safe when idle."""
