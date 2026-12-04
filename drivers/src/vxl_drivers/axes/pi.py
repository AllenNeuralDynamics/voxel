"""PI E-665 (E-816 interface) driver for a single closed-loop piezo axis, e.g. a P-725 PIFOC, on the linear axis API.

The E-665 is controlled through its built-in E-816 computer interface, so PIPython talks to it
with the E-816 GCS DLL. Firmware observed: ``PI-E816 V3.25``, single axis ``"A"``.

Notes on the E-816 command set (verified against the hardware):
    - Supported: MOV, MVR, MOV?, POS?, SVO, SVO?, ONT?, OVF?, SVA, SVA?, VOL?, SPA (decimal IDs), ERR?.
    - Not supported: STP/HLT, GOH/DFH, VEL/ACC, TMN?/TMX?. Speed and acceleration therefore cannot be set,
      homing moves to a configured position, and limits are enforced in software.
    - Native position units are micrometres, the unit of every linear axis.

It moves to positions only: it takes no steps on pulses and runs no sweeps (``abilities`` is empty).
"""

import time
from typing import Any

from rigup.interface import action, fact, stream
from vxlib.vector import Span

from vxl.devices.axes.continuous.base import AxisResolution, ScanAbility, ScanState, Sweep
from vxl.devices.axes.continuous.linear import LinearAxis
from vxl.devices.base import Pin

DLL_NAME = "E-816"
"""The GCS DLL PIPython loads for the E-665's E-816 interface."""


def _open_gcs() -> Any:
    """A PIPython ``GCSDevice`` on the E-816 DLL, not yet connected. PIPython is imported here, so this module loads
    without the extra."""
    try:
        from pipython import GCSDevice  # noqa: PLC0415 - the pi-piezo extra
    except ImportError as exc:
        raise ImportError("PIE665Axis needs PIPython: install the vxl-drivers 'pi-piezo' extra") from exc
    return GCSDevice(DLL_NAME)


class PIE665Axis(LinearAxis):
    """Linear axis for a PI E-665 piezo amplifier/servo controller (E-816 interface), in µm.

    Args:
        device_id: Device identifier.
        travel_um: Closed-loop travel range of the attached stage in µm (e.g. 100, 250 or 400 for P-725.1/.2/.4).
            Used as the default upper limit.
        serial_number: USB serial number of the controller (e.g. "111150532"). Used if ``com_port`` is None.
            If both are None, the first USB E-816 found is used.
        com_port: RS-232 COM port number to connect over serial instead of USB.
        baudrate: RS-232 baud rate.
        axis: Controller axis identifier.
        lower_limit: Software lower limit in µm. Defaults to 0.
        upper_limit: Software upper limit in µm. Defaults to ``travel_um``.
        home: Home position in µm. Defaults to the middle of the travel range.
        enable_servo: Switch the closed-loop servo on when connecting.
        poll_interval_s: Polling interval used while waiting for on-target.
        settle_tolerance_um: Max |position - target| (µm) for the axis to count as settled. The E-816 ONT flag
            alone is unreliable (it can assert before the move starts), so both must be satisfied.
        settle_samples: Consecutive settled readings required before await_movement returns.
        settle_time_s: Time a closed-loop step takes to settle, whatever its size. The E-816 sets no speed, so
            ``step_time`` gives this time, and ``speed`` reports the full travel over it. An estimate: measure it
            on the stage.

    - Positions are logical: :meth:`set_zero_here` and :meth:`set_logical_position` apply a software offset (the
      piezo sensor is absolute). Limits and home stay fixed physically when the offset changes, so ``limits``,
      read once as a fact, is stale after an offset or :meth:`set_limits` until the device is opened again; the
      controller and :meth:`move_to` always check the current limits.
    - :meth:`move_to` refuses a move while the servo is off.
    - :meth:`halt` retargets to the measured position: the E-816 has no stop command. It does nothing with the
      servo off.
    - ``fault`` is the amplifier's overflow (saturated piezo output).

    Note:
        The front-panel mode switch of the E-665 must be set to DIGITAL; in ANALOG mode the E-816 accepts
        commands but the amplifier ignores them.
    """

    def __init__(
        self,
        device_id: str,
        *,
        travel_um: float,
        serial_number: str | None = None,
        com_port: int | None = None,
        baudrate: int = 115200,
        axis: str = "A",
        lower_limit: float | None = None,
        upper_limit: float | None = None,
        home: float | None = None,
        enable_servo: bool = True,
        poll_interval_s: float = 0.005,
        settle_tolerance_um: float = 0.25,
        settle_samples: int = 3,
        settle_time_s: float = 0.03,
    ) -> None:
        super().__init__(device_id=device_id)
        if travel_um <= 0:
            raise ValueError(f"travel_um must be positive, got {travel_um}")
        if settle_time_s <= 0:
            raise ValueError(f"settle_time_s must be positive, got {settle_time_s}")
        self._axis = axis
        self._travel_um = float(travel_um)
        self._poll_interval_s = poll_interval_s
        self._settle_tolerance_um = settle_tolerance_um
        self._settle_samples = settle_samples
        self._settle_time_s = settle_time_s

        # Software offset (hardware µm) used by set_zero_here / set_logical_position: logical = hw - offset.
        self._offset_um = 0.0
        # Limits and home are stored in hardware µm so they stay fixed physically when the offset changes.
        self._lower_um = float(lower_limit) if lower_limit is not None else 0.0
        self._upper_um = float(upper_limit) if upper_limit is not None else self._travel_um
        if self._lower_um >= self._upper_um:
            raise ValueError(f"lower_limit ({lower_limit}) must be below upper_limit ({upper_limit})")
        self._home_um = float(home) if home is not None else (self._lower_um + self._upper_um) / 2

        self._dev = _open_gcs()
        if com_port is not None:
            self._dev.ConnectRS232(comport=com_port, baudrate=baudrate)
        else:
            if serial_number is None:
                found = self._dev.EnumerateUSB()
                if not found:
                    raise RuntimeError("No PI E-816/E-665 controller found on USB")
                serial_number = found[0].rsplit("SN", 1)[-1].strip()
            self._dev.ConnectUSB(serialnum=serial_number)

        if axis not in self._dev.axes:
            self._dev.CloseConnection()
            raise ValueError(f"Axis '{axis}' not found on controller (available: {self._dev.axes})")
        try:
            self._idn = self._dev.qIDN().strip()
            self._serial_number = self._dev.read(f"SSN? {self._axis}").strip()
            self.log.info("Connected to %s (SN %s), axis %s", self._idn, self._serial_number, axis)
            if enable_servo:
                self.servo = True
        except Exception:
            self._dev.CloseConnection()
            raise

    # Position helpers ________________________________________________________________________________________________

    def _logical_to_hw_um(self, position: float) -> float:
        return position + self._offset_um

    def _hw_um_to_logical(self, position_um: float) -> float:
        return position_um - self._offset_um

    def _hw_position_um(self) -> float:
        return float(self._dev.qPOS(self._axis)[self._axis])

    def _hw_target_um(self) -> float:
        return float(self._dev.qMOV(self._axis)[self._axis])

    def _check_target(self, target_um: float) -> None:
        if not (self._lower_um <= target_um <= self._upper_um):
            limits = self.limits
            raise ValueError(
                f"Target {self._hw_um_to_logical(target_um):.4f} µm is outside limits "
                f"[{limits.low:.4f}, {limits.high:.4f}] µm"
            )

    def _require_servo(self) -> None:
        if not self.servo:
            raise RuntimeError(f"Servo is off on axis {self._axis}; enable it before closed-loop moves")

    # The linear axis API _____________________________________________________________________________________________

    def _get_position(self) -> float:
        return self._hw_um_to_logical(self._hw_position_um())

    @property
    def is_moving(self) -> bool:
        if not self.servo:
            return False
        if not self.on_target:
            return True
        return abs(self._hw_position_um() - self._hw_target_um()) > self._settle_tolerance_um

    @property
    def scan_state(self) -> ScanState:
        return "idle"

    @property
    def fault(self) -> str | None:
        if self.overflow:
            return "piezo output saturated (overflow)"
        return None

    @property
    def limits(self) -> Span:
        return Span(self._hw_um_to_logical(self._lower_um), self._hw_um_to_logical(self._upper_um))

    @property
    def abilities(self) -> list[ScanAbility]:
        return []

    @property
    def pins(self) -> list[Pin]:
        return []

    @property
    def resolution(self) -> AxisResolution:
        """Any distance: the closed-loop target is a float in µm."""
        return AxisResolution()

    def _get_speed(self) -> float:
        """Nominal: the full travel over the settle time. The E-816 has no VEL."""
        return self._travel_um / self._settle_time_s

    def _set_speed(self, value: float) -> None:
        self.log.warning("E-665/E-816 does not support setting speed; ignoring %s", value)

    def _get_speed_range(self) -> Span:
        speed = self._get_speed()
        return Span(speed, speed)

    def _get_acceleration(self) -> float:
        """Nominal: the speed reached over the settle time. The E-816 has no ACC."""
        return self._get_speed() / self._settle_time_s

    def _set_acceleration(self, value: float) -> None:
        self.log.warning("E-665/E-816 does not support setting acceleration; ignoring %s", value)

    def _get_acceleration_range(self) -> Span:
        acceleration = self._get_acceleration()
        return Span(acceleration, acceleration)

    def move_to(self, position: float) -> None:
        target_um = self._logical_to_hw_um(position)
        self._check_target(target_um)
        self._require_servo()
        self._dev.MOV(self._axis, target_um)
        self.log.debug("Moving to %.4f µm", position)

    def halt(self) -> None:
        """Freeze the axis where it is. The E-816 has no STP/HLT, so it retargets to the measured position."""
        if self.servo:
            self._dev.MOV(self._axis, self._hw_position_um())
        self.log.debug("Halted axis %s", self._axis)

    def arm_steps(self, spacing: float, count: int, pin: str) -> float:
        raise NotImplementedError(f"{self.id} cannot step on pulses")

    def sweep(self, sweep: Sweep) -> Sweep:
        raise NotImplementedError(f"{self.id} cannot sweep")

    def run_up(self, speed: float) -> float:
        raise NotImplementedError(f"{self.id} cannot sweep")

    def step_time(self, spacing: float) -> float:
        """The settle time, whatever the spacing: an estimate set by ``settle_time_s``."""
        del spacing
        return self._settle_time_s

    # Homing, waiting, limits and offset ______________________________________________________________________________

    @action(label="Home", desc="Move to the configured home position (the E-816 has no reference move)")
    def go_home(self, *, wait: bool = False, timeout_s: float | None = None) -> None:
        self.move_to(self._hw_um_to_logical(self._home_um))
        if wait:
            self.await_movement(timeout_s=timeout_s)

    @action(label="Wait until still", desc="Wait until the axis is on target and settled")
    def await_movement(self, timeout_s: float | None = None) -> None:
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        settled = 0
        while True:
            settled = 0 if self.is_moving else settled + 1
            if settled >= self._settle_samples:
                return
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError(f"Axis {self._axis} did not reach target within {timeout_s} s")
            time.sleep(self._poll_interval_s)

    @action(label="Set limits", desc="Set the software travel limits, in µm")
    def set_limits(self, low: float, high: float) -> None:
        if high <= low:
            raise ValueError(f"the upper limit {high} must be above the lower limit {low}")
        self._lower_um = self._logical_to_hw_um(low)
        self._upper_um = self._logical_to_hw_um(high)

    @action(label="Zero here", desc="Make the current position 0 (a software offset)")
    def set_zero_here(self) -> None:
        self.set_logical_position(0.0)

    @action(label="Set logical position", desc="Call the current position this value (a software offset)")
    def set_logical_position(self, position: float) -> None:
        # The piezo sensor is absolute; apply a software offset instead of redefining the controller position.
        self._offset_um = self._hw_position_um() - position
        self.log.debug("Logical position set to %s µm (offset %.4f um)", position, self._offset_um)

    @property
    @stream("slow", label="Home Position", units="µm", desc="Where go_home moves to.")
    def home(self) -> float:
        return self._hw_um_to_logical(self._home_um)

    @home.setter
    def home(self, position: float) -> None:
        self._home_um = self._logical_to_hw_um(position)

    # Controller info / extras ________________________________________________________________________________________

    @property
    @fact(label="Controller ID")
    def idn(self) -> str:
        return self._idn

    @property
    @fact(label="Serial Number")
    def serial_number(self) -> str:
        return self._serial_number

    @property
    @stream(label="Servo", desc="Closed-loop servo state.")
    def servo(self) -> bool:
        return bool(self._dev.qSVO(self._axis)[self._axis])

    @servo.setter
    def servo(self, enabled: bool) -> None:
        if enabled and not self.servo:
            pos_before = self._hw_position_um()
            self._dev.SVO(self._axis, True)
            # Make sure the closed-loop target is where the stage already is, so enabling servo never jumps.
            self._dev.MOV(self._axis, pos_before)
            self.log.info("Servo enabled at %.4f um", pos_before)
        elif not enabled:
            self._dev.SVO(self._axis, False)
            self.log.info("Servo disabled")

    @property
    @stream(label="Piezo Voltage", units="V", desc="Output voltage of the amplifier.")
    def voltage(self) -> float:
        return float(self._dev.qVOL(self._axis)[self._axis])

    @property
    @stream(label="Overflow", desc="Whether the piezo output is saturated.")
    def overflow(self) -> bool:
        return bool(self._dev.qOVF(self._axis)[self._axis])

    @property
    @stream(label="Target Position", units="µm", desc="Closed-loop target position.")
    def target(self) -> float:
        return self._hw_um_to_logical(self._hw_target_um())

    @property
    @stream("fast", label="On Target")
    def on_target(self) -> bool:
        return bool(self._dev.qONT(self._axis)[self._axis])

    # Lifecycle _______________________________________________________________________________________________________

    def dispose(self) -> None:
        if self._dev.connected:
            self._dev.CloseConnection()
        self.log.info("Disconnected from E-665 axis %s", self._axis)


__all__ = ["PIE665Axis"]


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    log = logging.getLogger(__name__)
    ax = PIE665Axis("pi_z", travel_um=400.0, enable_servo=False)
    try:
        log.info("IDN: %s  SN: %s", ax.idn, ax.serial_number)
        log.info("servo: %s  position: %.4f µm  voltage: %.3f V", ax.servo, ax.position, ax.voltage)
    finally:
        ax.dispose()
