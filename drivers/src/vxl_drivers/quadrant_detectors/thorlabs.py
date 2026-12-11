"""Thorlabs Kinesis quadrant detector controllers over the APT protocol.

Install vxl-drivers[thorlabs]. pylablib speaks APT directly, so the Kinesis DLLs
are not needed: Windows uses the FTDI D2XX driver installed with Kinesis, and
Linux uses libftdi or the ftdi_sio kernel driver. Close the Kinesis GUI first;
only one program can open the controller. Supports the KPA101 K-Cube, TPA101
T-Cube, and TQD001 with a detector head such as the PDQ80A. Read-only access has
been checked on a KPA101 (firmware 2.0.3) with a PDQ80A head.

Example entry in a rig's devices mapping (replace the serial number)::

    beam_qd:
      target: vxl_drivers.quadrant_detectors.thorlabs.ThorlabsQuadrantDetector
      init:
        conn: "69254981"
        timeout_s: 3.0

conn is the 8-digit controller serial number or a serial port such as
/dev/ttyUSB0. Quote serial numbers in YAML so they stay strings.

The detector head forms the difference and sum signals in analog; the controller
never sees individual quadrants. Each property is one USB round trip. The driver
only reads the controller: it does not change the operation mode, PID gains, or
output routing, so a controller left in closed loop keeps driving its outputs.
Transactions are serialized. Disposing releases only this controller.

Command reference: https://github.com/AlexShkarin/pyLabLib/blob/main/pylablib/devices/Thorlabs/kinesis.py
"""

from math import isfinite
from threading import RLock
from typing import override

from pylablib.devices.Thorlabs import KinesisQuadDetector
from pylablib.devices.Thorlabs.kinesis import TQuadDetectorReadings
from rigup.interface import fact, stream

from vxl.devices.quadrant_detector import QuadrantDetector

SUPPORTED_MODELS = frozenset({"KPA101", "TPA101", "TQD001"})


class ThorlabsQuadrantDetector(QuadrantDetector):
    """KPA101-family controller; reads the beam signals without changing controller settings."""

    def __init__(self, device_id: str, *, conn: str, timeout_s: float = 3.0) -> None:
        if not isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be finite and positive")
        super().__init__(device_id=device_id)
        self._lock = RLock()
        self._inst: KinesisQuadDetector | None = KinesisQuadDetector(str(conn), timeout=timeout_s)
        try:
            self._initialize()
        except Exception as error:
            try:
                self.dispose()
            except Exception as cleanup_error:
                raise ExceptionGroup(
                    "Quadrant detector initialization and cleanup failed", [error, cleanup_error]
                ) from None
            raise

    def _initialize(self) -> None:
        info = self._connection().get_device_info()
        if info.model_no not in SUPPORTED_MODELS:
            raise RuntimeError(f"unsupported Kinesis controller {info.model_no!r}; expected a quadrant detector")
        self._model = str(info.model_no)
        self._serial_number = str(info.serial_no)
        self._firmware = str(info.fw_ver)

    @property
    @override
    def x_diff(self) -> float:
        return self._readings().xdiff

    @property
    @override
    def y_diff(self) -> float:
        return self._readings().ydiff

    @property
    @override
    def sum(self) -> float:
        return self._readings().sum

    @property
    @fact(label="Model")
    def model(self) -> str:
        """Controller model reported by the device, such as KPA101."""
        return self._model

    @property
    @fact(label="Serial Number")
    def serial_number(self) -> str:
        """Controller serial number reported by the device."""
        return self._serial_number

    @property
    @fact(label="Firmware")
    def firmware(self) -> str:
        """Controller firmware version reported by the device."""
        return self._firmware

    @property
    @stream("slow", label="Operation Mode")
    def operation_mode(self) -> str:
        """Monitor, open_loop, closed_loop, or auto_loop; set it on the controller or in Kinesis."""
        with self._lock:
            return str(self._connection().get_operation_mode())

    def _readings(self) -> TQuadDetectorReadings:
        with self._lock:
            return self._connection().get_readings()

    def _connection(self) -> KinesisQuadDetector:
        if self._inst is None:
            raise RuntimeError("quadrant detector is closed")
        return self._inst

    @override
    def dispose(self) -> None:
        """Close this controller connection; repeated calls are harmless."""
        with self._lock:
            if self._inst is not None:
                self._inst.close()
                self._inst = None
