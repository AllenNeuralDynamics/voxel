"""
XYZ Stage Joystick Controller
==============================
Hardware:
  - X/Y axes : PI V-827 stages via ACS ECM31091C controller (SPiiPlusPython)
  - Z axis   : PI V-208 stage via PI C-414 controller (pipython)
  - Joystick : PI Engineering XK-12

Controls:
  Joystick X/Y         → X/Y stage continuous jog
  Key 1  (hold)        → Z move UP   (release to stop)
  Key 2  (hold)        → Z move DOWN (release to stop)
  Key 3  (press)       → E-STOP all axes
  Key 4  (press)       → Re-enable ACS axes
  Key 5  (press)       → Home Z axis

Dependencies:
  pip install pipython pygame pywinusb
  SPiiPlusPython — installed with the ACS software suite

Usage:
  python joystick_xyz_control.py
"""

import sys
import time
import threading
import logging
import pygame
import SPiiPlusPython as sp

try:
    from pipython import GCSDevice, GCSError, pitools
    HAS_PIPYTHON = True
except ImportError:
    HAS_PIPYTHON = False
    print("[WARN] pipython not found — Z axis disabled.")

try:
    import pywinusb.hid as hid
    HAS_PYWINUSB = True
except ImportError:
    HAS_PYWINUSB = False
    print("[WARN] pywinusb not found — keys disabled. pip install pywinusb")

# ─────────────────────────────────────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────────────────────────────────────
CONFIG = {
    # ACS controller
    "acs_host":  "10.0.0.100",
    "axis_x":    0,
    "axis_y":    1,
    "xy_vel":    100.0,               # mm/s
    "xy_accel":  200.0,              # mm/s²
    "x_min":     -5.0,
    "x_max":     495.0,
    "y_min":     -5.0,
    "y_max":     495.0,

    # PI C-414 / V-208 (Z stage)
    "z_controller": "C-414",
    "z_serial":     "0424005247",
    "z_axis":       "1",
    "z_vel":        1,             # mm/s
    "z_min":        0.0,
    "z_max":        7.0,

    # Joystick axes (pygame)
    "joystick_index": 0,
    "deadzone":       0.05,
    "poll_hz":        50,
    "joy_axis_x":     0,
    "joy_axis_y":     1,
    "joy_invert_x":   True,
    "joy_invert_y":   True,

    # XK-12 physical key → index mapping (confirmed from HID report):
    #   Physical key 1  → index 0  (byte[3] bit 0 = 0x01)
    #   Physical key 2  → index 1  (byte[3] bit 1 = 0x02)
    #   Physical key 3  → index 2  (byte[3] bit 2 = 0x04)
    #   Physical key 4  → index 3  (byte[3] bit 3 = 0x08)
    #   Physical key 5  → index 4  (byte[3] bit 4 = 0x10)
    #   Physical key 6  → index 5  (byte[3] bit 5 = 0x20)
    #   Physical key 7  → index 6  (byte[3] bit 6 = 0x40)
    #   Physical key 8  → index 7  (byte[3] bit 7 = 0x80)
    #   Physical key 9  → index 8  (byte[4] bit 0 = 0x01)
    #   Physical key 10 → index 9  (byte[4] bit 1 = 0x02)
    #   Physical key 11 → index 10 (byte[4] bit 2 = 0x04)
    #   Physical key 12 → index 11 (byte[4] bit 3 = 0x08)
    "key_z_up":    0,                # physical key 1 → Z UP
    "key_z_down":  1,                # physical key 2 → Z DOWN
    "key_estop":   2,                # physical key 3 → E-STOP
    "key_enable":  3,                # physical key 4 → re-enable
    "key_home_z":  4,                # physical key 5 → home Z

    # XK-12 USB HID identifiers
    "xkeys_vendor_id":  0x05F3,      # PI Engineering vendor ID
    "xkeys_usage_page": 0x000C,      # HID Consumer Page
}
# ─────────────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("joystick")


def apply_deadzone(value: float, deadzone: float) -> float:
    if abs(value) < deadzone:
        return 0.0
    sign = 1.0 if value > 0 else -1.0
    return sign * (abs(value) - deadzone) / (1.0 - deadzone)


# =============================================================================
# XK-12 KEY READER  — pywinusb raw HID
# =============================================================================

class XKeysReader:
    """
    Reads key states from XK-12 via raw HID reports using pywinusb.
    Keys are reported as bitmask in bytes 2-3 of the input report.
    key_index 0-7  → byte 2 bits 0-7
    key_index 8-11 → byte 3 bits 0-3
    """

    def __init__(self, vendor_id: int, usage_page: int):
        self.vendor_id  = vendor_id
        self.usage_page = usage_page
        self._device    = None
        self._key_state = [False] * 32   # up to 32 keys
        self._prev_state= [False] * 32
        self._lock      = threading.Lock()
        self._raw_report= []             # last raw report for diagnostics

    def connect(self):
        if not HAS_PYWINUSB:
            log.warning("[KEYS] pywinusb not available.")
            return False

        # Find XK-12 HID device by vendor ID
        all_devices = hid.find_all_hid_devices()
        xkeys_devs  = [d for d in all_devices
                       if d.vendor_id == self.vendor_id]

        if not xkeys_devs:
            log.warning(f"[KEYS] No XK-12 device found (VID=0x{self.vendor_id:04X}).")
            log.warning("       Keys disabled — check USB connection.")
            return False

        # Use the first matching device that has an input report
        for dev in xkeys_devs:
            try:
                dev.open()
                dev.set_raw_data_handler(self._on_data)
                self._device = dev
                log.info(f"[KEYS] Connected: {dev.product_name} "
                         f"(VID=0x{dev.vendor_id:04X} PID=0x{dev.product_id:04X})")
                return True
            except Exception as exc:
                log.warning(f"[KEYS] Could not open device: {exc}")
                continue

        log.warning("[KEYS] Could not open any XK-12 device.")
        return False

    def _on_data(self, data: list):
        """
        Callback fired by pywinusb on every HID input report.
        From actual HID report observation:
          Key 1 pressed  → byte[3] = 0x01
          Key 2 pressed  → byte[3] = 0x02
          Key 3 pressed  → byte[3] = 0x04
          ...
          Key 9 pressed  → byte[4] = 0x01  (overflow to next byte)
        Keys are packed as bitmask starting at byte index 3.
        key_index 0  = byte[3] bit 0  = physical key 1
        key_index 1  = byte[3] bit 1  = physical key 2
        ...
        key_index 7  = byte[3] bit 7  = physical key 8
        key_index 8  = byte[4] bit 0  = physical key 9
        key_index 9  = byte[4] bit 1  = physical key 10
        key_index 10 = byte[4] bit 2  = physical key 11
        key_index 11 = byte[4] bit 3  = physical key 12
        """
        with self._lock:
            self._raw_report = data[:]
            if len(data) >= 5:
                byte3 = data[3] if data[3] is not None else 0
                byte4 = data[4] if data[4] is not None else 0
                for bit in range(8):
                    self._key_state[bit]     = bool(byte3 & (1 << bit))
                    self._key_state[bit + 8] = bool(byte4 & (1 << bit))

    def get_key(self, idx: int) -> bool:
        """True if key idx is currently held."""
        with self._lock:
            return self._key_state[idx] if idx < len(self._key_state) else False

    def get_raw(self) -> list:
        with self._lock:
            return self._raw_report[:]

    def close(self):
        if self._device:
            try:
                self._device.close()
            except Exception:
                pass
            self._device = None
            log.info("[KEYS] Closed.")


# =============================================================================
# ACS XY CONTROLLER
# =============================================================================

class ACSController:

    def __init__(self, cfg: dict):
        self.host  = cfg["acs_host"]
        self.ax    = cfg["axis_x"]
        self.ay    = cfg["axis_y"]
        self.accel = cfg["xy_accel"]
        self.x_min = cfg["x_min"]
        self.x_max = cfg["x_max"]
        self.y_min = cfg["y_min"]
        self.y_max = cfg["y_max"]
        self._h    = None

    def connect(self):
        port = sp.EthernetCommOption.ACSC_SOCKET_STREAM_PORT
        log.info(f"[ACS] Connecting to {self.host}:{port} ...")
        self._h = sp.OpenCommEthernetTCP(self.host, port)
        if self._h == -1:
            raise ConnectionError(
                f"OpenCommEthernetTCP failed. "
                f"Check IP={self.host}, controller powered, MMI disconnected."
            )
        log.info("[ACS] Connected.")

    def enable(self):
        for idx in (self.ax, self.ay):
            sp.Command(self._h, f"ENABLE ({idx})")
        log.info(f"[ACS] Axes {self.ax},{self.ay} enabled.")

    def clear_faults(self):
        for idx in (self.ax, self.ay):
            sp.Command(self._h, f"FAULTCLR ({idx})")
        time.sleep(0.1)

    def stop_all(self):
        for idx in (self.ax, self.ay):
            try:
                sp.Command(self._h, f"HALT ({idx})")
            except Exception:
                pass

    def jog(self, vx: float, vy: float, dt: float):
        for idx, vel in ((self.ax, vx), (self.ay, vy)):
            if vel == 0.0:
                sp.Command(self._h, f"HALT ({idx})")
            else:
                step = vel * dt
                sp.Command(self._h, f"VEL({idx}) = {abs(vel) * 2:.6f}")
                sp.Command(self._h, f"ACC({idx}) = {self.accel:.6f}")
                sp.Command(self._h, f"DEC({idx}) = {self.accel:.6f}")
                sp.Command(self._h, f"PTP/r ({idx}), {step:.6f}")

    def get_pos(self):
        px, py = 0.0, 0.0
        try:
            px = float(sp.Command(self._h, f"?FPOS({self.ax})"))
        except Exception:
            pass
        try:
            py = float(sp.Command(self._h, f"?FPOS({self.ay})"))
        except Exception:
            pass
        return px, py

    def close(self):
        if self._h is not None:
            self.stop_all()
            sp.CloseComm(self._h)
            self._h = None
            log.info("[ACS] Connection closed.")


# =============================================================================
# PI Z CONTROLLER
# =============================================================================

class PIZController:

    def __init__(self, cfg: dict):
        self.cfg      = cfg
        self.axis     = cfg["z_axis"]
        self._dev     = None
        self._jog_vel = 0.0
        self._running = False
        self._thread  = None

    def connect(self):
        if not HAS_PIPYTHON:
            log.warning("[Z] pipython not available — Z axis disabled.")
            return
        log.info(f"[Z] Connecting to C-414 (serial {self.cfg['z_serial']}) ...")
        self._dev = GCSDevice(self.cfg["z_controller"])
        self._dev.ConnectUSB(self.cfg["z_serial"])
        log.info(f"[Z] Connected: {self._dev.qIDN().strip()}")

        servo_on = self._dev.qSVO(self.axis).get(self.axis, False)
        if not servo_on:
            pitools.setservo(self._dev, self.axis, states=True)
            time.sleep(0.5)
        log.info("[Z] Servo ON.")

        try:
            if not self._dev.qFRF(self.axis).get(self.axis, False):
                log.warning("[Z] Not referenced — performing reference move.")
                try:
                    self._dev.SPA(self.axis, 0x49, self.cfg["z_vel"])
                except Exception:
                    pass
                self._dev.FRF(self.axis)
                pitools.waitontarget(self._dev, self.axis, timeout=120)
                log.info("[Z] Referenced.")
        except Exception as exc:
            log.warning(f"[Z] Reference check failed: {exc}")

        try:
            if self._dev.qSPA(self.axis, 0x07)[self.axis][0x07] < 0.0005:
                self._dev.SPA(self.axis, 0x07, 0.0005)
        except Exception:
            pass

        self._dev.VEL({self.axis: self.cfg["z_vel"]})
        log.info(f"[Z] Ready. Velocity = {self.cfg['z_vel']} mm/s")

    def home(self):
        if not self._dev:
            return
        try:
            self._dev.FRF(self.axis)
            pitools.waitontarget(self._dev, self.axis, timeout=120)
            log.info("[Z] Homing complete.")
        except GCSError as exc:
            log.error(f"[Z] Home error: {exc}")

    def stop(self):
        self._jog_vel = 0.0
        if self._dev:
            try:
                self._dev.STP()
            except GCSError:
                pass

    def set_jog_velocity(self, vel: float):
        self._jog_vel = vel

    def _jog_loop(self):
        dt = 1.0 / self.cfg["poll_hz"]
        while self._running:
            vel = self._jog_vel
            if vel != 0.0 and self._dev:
                try:
                    pos    = self._dev.qPOS(self.axis)[self.axis]
                    target = max(self.cfg["z_min"],
                                 min(self.cfg["z_max"], pos + vel * dt))
                    if abs(target - pos) > 1e-7:
                        self._dev.VEL({self.axis: abs(vel)})
                        self._dev.MOV(self.axis, target)
                except GCSError as exc:
                    log.error(f"[Z] Jog error: {exc}")
            time.sleep(dt)

    def start_jog_thread(self):
        self._running = True
        self._thread  = threading.Thread(target=self._jog_loop, daemon=True)
        self._thread.start()

    def get_pos(self) -> float:
        if not self._dev:
            return 0.0
        try:
            return self._dev.qPOS(self.axis)[self.axis]
        except GCSError:
            return 0.0

    def close(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)
        if self._dev:
            self.stop()
            pos = self.get_pos()
            log.info(f"[Z] Closing at {pos:.4f} mm (servo left ON).")
            self._dev.CloseConnection()
            self._dev = None
            log.info("[Z] Connection closed.")


# =============================================================================
# MAIN
# =============================================================================

def main():
    cfg = CONFIG

    # ── Joystick (pygame — axes only) ──────────────────────────────────────
    pygame.init()
    pygame.joystick.init()

    if pygame.joystick.get_count() == 0:
        log.error("No joystick found. Connect the XK-12 and retry.")
        sys.exit(1)

    joy = pygame.joystick.Joystick(cfg["joystick_index"])
    joy.init()
    log.info(f"[JOY] {joy.get_name()}  axes={joy.get_numaxes()}")

    # ── XK-12 keys (pywinusb — raw HID) ───────────────────────────────────
    keys = XKeysReader(cfg["xkeys_vendor_id"], cfg["xkeys_usage_page"])
    keys_ok = keys.connect()
    if not keys_ok:
        log.warning("[KEYS] Running without key support — Z and E-STOP keys disabled.")

    # ── ACS XY ─────────────────────────────────────────────────────────────
    acs = ACSController(cfg)
    try:
        acs.connect()
        acs.clear_faults()
        acs.enable()
    except Exception as exc:
        log.error(f"[ACS] Connection failed: {exc}")
        keys.close()
        pygame.quit()
        sys.exit(1)

    # ── PI Z ───────────────────────────────────────────────────────────────
    z = PIZController(cfg)
    try:
        z.connect()
        z.start_jog_thread()
    except Exception as exc:
        log.warning(f"[Z] Connection failed: {exc} — Z disabled.")

    # ── State ──────────────────────────────────────────────────────────────
    dt             = 1.0 / cfg["poll_hz"]
    prev_key_state = {k: False for k in
                      ["key_estop", "key_enable", "key_home_z"]}

    print("\n── XYZ Stage Joystick Control ───────────────────────────────")
    print("  Joystick X/Y     → X/Y stage")
    print(f"  Key {cfg['key_z_up']+1} (hold)      → Z UP   ({cfg['z_vel']} mm/s)")
    print(f"  Key {cfg['key_z_down']+1} (hold)      → Z DOWN ({cfg['z_vel']} mm/s)")
    print(f"  Key {cfg['key_estop']+1}              → E-STOP")
    print(f"  Key {cfg['key_enable']+1}              → Re-enable ACS")
    print(f"  Key {cfg['key_home_z']+1}              → Home Z")
    print("  Ctrl+C           → Quit")
    if keys_ok:
        print("\n[DIAG] Raw HID report (press a key to see it change):")
    print("─────────────────────────────────────────────────────────────\n")

    try:
        while True:
            pygame.event.pump()

            n_axes = joy.get_numaxes()
            ax_x   = cfg["joy_axis_x"]
            ax_y   = cfg["joy_axis_y"]

            # ── Read joystick X/Y ──────────────────────────────────────
            raw_x = joy.get_axis(ax_x) if n_axes > ax_x else 0.0
            raw_y = joy.get_axis(ax_y) if n_axes > ax_y else 0.0
            if cfg["joy_invert_x"]: raw_x = -raw_x
            if cfg["joy_invert_y"]: raw_y = -raw_y
            jx = apply_deadzone(raw_x, cfg["deadzone"])
            jy = apply_deadzone(raw_y, cfg["deadzone"])

            # ── Read XK-12 keys via raw HID ────────────────────────────
            k_z_up   = keys.get_key(cfg["key_z_up"])
            k_z_down = keys.get_key(cfg["key_z_down"])
            k_estop  = keys.get_key(cfg["key_estop"])
            k_enable = keys.get_key(cfg["key_enable"])
            k_home   = keys.get_key(cfg["key_home_z"])

            # Z velocity from held keys
            if k_z_up and not k_z_down:
                vz_cmd = cfg["z_vel"]
            elif k_z_down and not k_z_up:
                vz_cmd = -cfg["z_vel"]
            else:
                vz_cmd = 0.0

            # Edge-triggered keys (rising edge only)
            if k_estop and not prev_key_state["key_estop"]:
                print("\n[!] E-STOP — halting all axes.")
                acs.stop_all()
                z.stop()
            if k_enable and not prev_key_state["key_enable"]:
                print("\n[ACS] Re-enabling axes ...")
                acs.clear_faults()
                acs.enable()
            if k_home and not prev_key_state["key_home_z"]:
                z.stop()
                threading.Thread(target=z.home, daemon=True).start()

            prev_key_state["key_estop"]  = k_estop
            prev_key_state["key_enable"] = k_enable
            prev_key_state["key_home_z"] = k_home

            # ── Position limits ────────────────────────────────────────
            px, py = acs.get_pos()
            pz     = z.get_pos()

            if px <= cfg["x_min"] and jx < 0:    jx = 0.0
            if px >= cfg["x_max"] and jx > 0:    jx = 0.0
            if py <= cfg["y_min"] and jy < 0:    jy = 0.0
            if py >= cfg["y_max"] and jy > 0:    jy = 0.0
            if pz <= cfg["z_min"] and vz_cmd < 0: vz_cmd = 0.0
            if pz >= cfg["z_max"] and vz_cmd > 0: vz_cmd = 0.0

            # ── Send commands ──────────────────────────────────────────
            vx_cmd = jx * cfg["xy_vel"]
            vy_cmd = jy * cfg["xy_vel"]

            acs.jog(vx_cmd, vy_cmd, dt)
            z.set_jog_velocity(vz_cmd)

            # ── Status ─────────────────────────────────────────────────
            z_lbl = "UP" if vz_cmd > 0 else ("DN" if vz_cmd < 0 else "  ")
            raw   = keys.get_raw()
            raw_s = " ".join(f"{b:02X}" for b in raw) if raw else "no data"
            sys.stdout.write(
                f"\r[X:{px:8.3f}  Y:{py:8.3f}  Z:{pz:7.4f}mm]  "
                f"Vx:{vx_cmd:+6.1f}  Vy:{vy_cmd:+6.1f}  Z:[{z_lbl}]  "
                # f"HID:[{raw_s}]   "
            )
            sys.stdout.flush()

            time.sleep(dt)

    except KeyboardInterrupt:
        print("\n\n[INFO] Ctrl+C — shutting down.")

    finally:
        print("[INFO] Stopping motion and closing connections ...")
        try:
            acs.stop_all()
        except Exception:
            pass
        try:
            z.stop()
        except Exception:
            pass
        acs.close()
        z.close()
        keys.close()
        pygame.quit()
        print("[INFO] Done.")


if __name__ == "__main__":
    main()