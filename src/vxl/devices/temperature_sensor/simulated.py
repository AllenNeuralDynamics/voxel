"""A temperature sensor that reports the temperature it is given, for tests and simulated rigs."""

from math import isfinite

from rigup.interface import number, stream

from .base import TemperatureSensor


class SimulatedTemperatureSensor(TemperatureSensor):
    """An ideal sensor reporting the temperature it is given (22 °C unless set), without noise, drift or delay.

    Set :attr:`simulated_temperature` directly or through rig defaults. Once disposed, every read raises."""

    def __init__(self, device_id: str, temperature: float = 22.0) -> None:
        super().__init__(device_id=device_id)
        self._closed = False
        self._temperature = _checked(temperature)  # not through the property, which would clamp

    @property
    def temperature(self) -> float | None:
        self._ensure_open()
        return self._temperature

    @number(minimum=-273.15)
    @stream(label="Simulated Temperature", units="°C")
    def simulated_temperature(self) -> float:
        """Temperature the sensor reports, supplied by the caller."""
        self._ensure_open()
        return self._temperature

    @simulated_temperature.setter
    def simulated_temperature(self, value: float) -> None:
        self._ensure_open()
        self._temperature = _checked(value)

    def dispose(self) -> None:
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("temperature sensor is closed")


def _checked(value: float) -> float:
    if not isfinite(value) or value < -273.15:
        raise ValueError("temperature must be finite and not below absolute zero")
    return float(value)


__all__ = ["SimulatedTemperatureSensor"]
