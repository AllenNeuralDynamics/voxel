"""A quadrant detector: a four-quadrant photodiode that reports where a beam falls on it."""

from abc import abstractmethod

from rigup.device import Device
from rigup.interface import stream

from vxl.devices.base import DeviceType


class QuadrantDetector(Device, kind=DeviceType.QUADRANT_DETECTOR):
    """A four-quadrant photodiode that reports the position and total signal of a beam, for beam alignment and drift
    monitoring.

    Quadrants follow the Cartesian convention, viewed facing the detector::

        Q2 | Q1
        ---+---
        Q3 | Q4

    What a driver must make true:

    - :attr:`x_diff` is (Q1 + Q4) - (Q2 + Q3) and :attr:`y_diff` is (Q1 + Q2) - (Q3 + Q4). They are not divided by
      :attr:`sum`; divide by it for a position that does not depend on beam power.
    - :attr:`sum` is Q1 + Q2 + Q3 + Q4, proportional to the power reaching the detector.
    - Each property is its own reading, so values read one after another are not simultaneous. Averaging and
      settling belong to the caller."""

    @property
    @stream(label="X Difference", units="V")
    @abstractmethod
    def x_diff(self) -> float: ...

    @property
    @stream(label="Y Difference", units="V")
    @abstractmethod
    def y_diff(self) -> float: ...

    @property
    @stream(label="Sum", units="V")
    @abstractmethod
    def sum(self) -> float: ...


__all__ = ["QuadrantDetector"]
