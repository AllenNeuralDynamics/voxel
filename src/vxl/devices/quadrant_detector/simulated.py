"""A quadrant detector that reads the beam it is given, for tests and simulated rigs."""

from rigup.interface import number, stream

from .base import QuadrantDetector


class SimulatedQuadrantDetector(QuadrantDetector):
    """An ideal detector without noise or saturation that reads the beam it is given. It starts with a centered 5 V
    beam. A beam signal must be finite, and a negative sum is clamped to 0 V. Once disposed, every read raises."""

    def __init__(self, device_id: str) -> None:
        super().__init__(device_id=device_id)
        self._beam_x_diff = 0.0
        self._beam_y_diff = 0.0
        self._beam_sum = 5.0
        self._closed = False

    @property
    def x_diff(self) -> float:
        self._ensure_open()
        return self._beam_x_diff

    @property
    def y_diff(self) -> float:
        self._ensure_open()
        return self._beam_y_diff

    @property
    def sum(self) -> float:
        self._ensure_open()
        return self._beam_sum

    @number()
    @stream(label="Simulated X Difference", units="V")
    def beam_x_diff(self) -> float:
        self._ensure_open()
        return self._beam_x_diff

    @beam_x_diff.setter
    def beam_x_diff(self, value: float) -> None:
        self._ensure_open()
        self._beam_x_diff = value

    @number()
    @stream(label="Simulated Y Difference", units="V")
    def beam_y_diff(self) -> float:
        self._ensure_open()
        return self._beam_y_diff

    @beam_y_diff.setter
    def beam_y_diff(self, value: float) -> None:
        self._ensure_open()
        self._beam_y_diff = value

    @number(minimum=0.0)
    @stream(label="Simulated Sum", units="V")
    def beam_sum(self) -> float:
        self._ensure_open()
        return self._beam_sum

    @beam_sum.setter
    def beam_sum(self, value: float) -> None:
        self._ensure_open()
        self._beam_sum = value

    def dispose(self) -> None:
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("quadrant detector is closed")


__all__ = ["SimulatedQuadrantDetector"]
