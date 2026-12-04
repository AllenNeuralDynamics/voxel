"""A temperature sensor: a sample, enclosure, optics or room sensor that reports one temperature."""

from abc import abstractmethod

from rigup.device import Device
from rigup.interface import stream

from vxl.devices.base import DeviceType


class TemperatureSensor(Device, kind=DeviceType.TEMPERATURE_SENSOR):
    """An optional rig device reporting one temperature: a sample, enclosure, optics or room sensor.

    The instrument decides what the reading stands for. A device with several sensors (for example an internal
    sensor and plug-in probes) picks the one :attr:`temperature` reports and may expose the others, and readings such
    as relative humidity, as device-specific properties. Readings are taken when asked; averaging, logging and
    alarms belong to the caller.

    What a driver must make true:

    - :attr:`temperature` is a finite reading in °C, or ``None`` when the selected sensor is missing, such as an
      empty probe socket. A failed measurement raises.
    - :meth:`dispose` releases the connection, and repeated calls are harmless."""

    @property
    @stream(label="Temperature", units="°C")
    @abstractmethod
    def temperature(self) -> float | None: ...


__all__ = ["TemperatureSensor"]
