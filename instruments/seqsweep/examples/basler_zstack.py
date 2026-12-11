import os
import sys
import time
import threading
import logging
from datetime import datetime
from typing import Optional, List
import numpy as np
from pypylon import pylon, genicam
from pipython import GCSDevice, pitools
import SPiiPlusPython as sp

def _prompt_float(label: str, default: Optional[float] = None) -> float:
    suffix = f" [{default}]" if default is not None else ""
    while True:
        raw = input(f"  {label}{suffix}: ").strip()
        if raw == "" and default is not None:
            return float(default)
        try:
            return float(raw)
        except ValueError:
            print("    -> Please enter a number.")


# ACS XY stage
_ACS_HOST       = "10.0.0.100"
_ACS_PORT       = 701   # not used directly — code uses sp.EthernetCommOption.ACSC_SOCKET_STREAM_PORT
_ACS_BUFFER     = 1
_ACSPL_PRG      = r"C:\Users\svc_mpe\Documents\stage_buffer_110326.prg"
_XY_TIMEOUT_S   = 180.0

# Basler camera
_CAMERA_SERIAL  = "40770861"

_Z_SERIAL = "0424005247"

_STRIPS_PER_LAYER = 0

# Frame grabber (applet) settings
_MCF_FILE    = r"C:\Users\svc_mpe\Documents\line mode.mcf"

# Camera settings
_CAMERA_FILE = r"C:\Users\svc_mpe\Documents\line scan mode.genicam.parameters.txt"


# _OUTPUT_ROOT = r"C:\BaslerData\RawImages"
_OUTPUT_ROOT = r"D:\Phase 2 Data"


def collect_parameters() -> dict:
    """
    Prompt for the Z-stack parameters.
    """
    print()
    print("=" * 60)
    print("  TDI Z-STACK EXPERIMENT — PARAMETER SETUP")
    print("=" * 60)

    # ── Z stage ──────────────────────────────────────────────────────────────
    print("\n[1] Z Stage (PI C-414)")
    z_start    = _prompt_float("Z start position (mm)", default=0.0)
    z_end      = _prompt_float("Z end position   (mm)", default=0.050)
    z_step     = _prompt_float("Z step size      (mm)", default=0.010)
    z_velocity = _prompt_float("Z velocity (mm/s) [recommend 0.5-2.0]", default=1.0)
    z_settle   = _prompt_float("Z settle delay   (s)  [0 = move on at once]",  default=0.0)


    if z_step <= 0:
        print("    ERROR: Z step must be greater than 0. Please re-enter.")
        z_step = _prompt_float("Z step size (mm)", default=0.010)

    if round(z_start, 6) == round(z_end, 6):
        # Single position
        z_positions = [round(z_start, 6)]
    elif z_start < z_end:
        # Moving in positive direction
        z_positions = []
        z = z_start
        while round(z, 6) <= round(z_end, 6) + 1e-9:
            z_positions.append(round(z, 6))
            z += z_step
    else:
        # Moving in negative direction (start > end) — step downward
        z_positions = []
        z = z_start
        while round(z, 6) >= round(z_end, 6) - 1e-9:
            z_positions.append(round(z, 6))
            z -= z_step

    if not z_positions:
        print(f"    ERROR: No Z positions generated. "
              f"Check start={z_start}, end={z_end}, step={z_step}.")
        raise ValueError("No Z positions generated.")

    if len(z_positions) == 1:
        print(f"  -> 1 Z slice (single position): [{z_positions[0]}]")
    else:
        print(f"  -> {len(z_positions)} Z slice(s): {z_positions}")

    # ── Config files
    for label, path in (("Frame grabber .mcf", _MCF_FILE), ("Camera settings", _CAMERA_FILE)):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"{label} file not found: {path}")

    print()
    print("=" * 60)
    print("  SYSTEM (hardcoded)")
    print(f"  ACS:      {_ACS_HOST}:{_ACS_PORT}  buffer={_ACS_BUFFER}")
    print(f"  PRG:      {_ACSPL_PRG}")
    print(f"  Camera:   Basler, serial {_CAMERA_SERIAL}  strips per layer={_STRIPS_PER_LAYER or 'unknown'}")
    print(f"  Output:   {_OUTPUT_ROOT}")
    print(f"  MCF:      {_MCF_FILE}")
    print(f"  Camera settings: {_CAMERA_FILE}")
    print("=" * 60)
    print("  PARAMETERS CONFIRMED — starting experiment")
    print("=" * 60)
    print()

    return dict(
        z_positions    = z_positions,
        z_velocity     = z_velocity,
        z_settle_s     = z_settle,
        z_serial       = _Z_SERIAL,
        acs_host       = _ACS_HOST,
        acs_port       = _ACS_PORT,
        acs_buffer     = _ACS_BUFFER,
        acspl_prg      = _ACSPL_PRG,
        xy_timeout_s   = _XY_TIMEOUT_S,
        camera_serial  = _CAMERA_SERIAL,
        strips_per_layer = _STRIPS_PER_LAYER,
        mcf_file       = _MCF_FILE,
        camera_file    = _CAMERA_FILE,
        output_root    = _OUTPUT_ROOT,
    )


# =============================================================================
# LOGGING
# =============================================================================

def _make_logger(output_root: str) -> logging.Logger:
    os.makedirs(output_root, exist_ok=True)
    ts       = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    log_path = os.path.join(output_root, f"experiment_{ts}.log")

    logger = logging.getLogger("experiment")
    logger.setLevel(logging.DEBUG)
    fmt = logging.Formatter(
        "%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S"
    )
    fh = logging.FileHandler(log_path)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    import io
    utf8_stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                   errors="replace", line_buffering=True)
    ch = logging.StreamHandler(utf8_stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)
    logger.info(f"Log -> {log_path}")
    return logger


# =============================================================================
# PI Z STAGE
# =============================================================================

class ZStage:
    def __init__(self, axis: str, velocity: float, serial: str, log: logging.Logger):
        self.axis     = axis
        self.velocity = velocity
        self.serial   = serial
        self.log      = log
        self._dev: Optional[GCSDevice] = None

    def connect(self):
        self._dev = GCSDevice("C-414")
        self._dev.ConnectUSB(self.serial)
        self.log.info(f"Z stage connected: {self._dev.qIDN().strip()}")

        # Only enable servo if it is not already on.
        servo_on = self._dev.qSVO(self.axis).get(self.axis, False)
        if not servo_on:
            self.log.info("Z stage servo was OFF — enabling servo.")
            pitools.setservo(self._dev, self.axis, states=True)
            time.sleep(0.5)  # let servo stabilise
        else:
            self.log.info("Z stage servo already ON — skipping enable.")

        # Check if axis is referenced. The C-414 requires referencing before
        # it accepts absolute MOV commands. qFRF() returns True if referenced.
        try:
            referenced = self._dev.qFRF(self.axis).get(self.axis, False)
            if not referenced:
                self.log.warning(
                    "Z stage axis is NOT referenced — performing reference move. "
                    "Stage will move to find its reference mark."
                )
                try:
                    self._dev.SPA(self.axis, 0x49, self.velocity)
                    self.log.info(
                        f"Reference move velocity set to {self.velocity} mm/s"
                    )
                except Exception:
                    self.log.warning(
                        "Could not set reference velocity (param 0x49) — "
                        "controller will use its default reference speed."
                    )
                self._dev.FRF(self.axis)
                pitools.waitontarget(self._dev, self.axis, timeout=120)
                self.log.info("Z stage referenced successfully.")
            else:
                self.log.info("Z stage axis already referenced.")
        except Exception as exc:
            self.log.warning(f"Could not check/set reference: {exc}")

        try:
            current_window = self._dev.qSPA(self.axis, 0x07)[self.axis][0x07]
            self.log.info(f"Z stage on-target window (0x07): {current_window} mm")
            if current_window < 0.0005:
                self._dev.SPA(self.axis, 0x07, 0.0005)
                self.log.info("Z stage on-target window set to 0.0005 mm (500 nm)")
        except Exception as exc:
            self.log.warning(f"Could not read/set on-target window: {exc}")

        # Set velocity
        self._dev.VEL({self.axis: self.velocity})
        actual_vel = self._dev.qVEL(self.axis)[self.axis]
        self.log.info(f"Z stage servo ON, velocity set to {actual_vel:.4f} mm/s")

    def move_to(self, position: float):
        current = self._dev.qPOS(self.axis)[self.axis]
        distance = abs(position - current)
        self.log.info(
            f"Z stage moving {current:.4f} -> {position:.4f} mm "
            f"(distance={distance:.4f} mm, vel={self.velocity} mm/s)"
        )
        self._dev.VEL({self.axis: self.velocity})
        self._dev.MOV(self.axis, position)

        pitools.waitontarget(self._dev, self.axis, timeout=300)
        actual = self._dev.qPOS(self.axis)[self.axis]
        self.log.info(f"Z stage on target: {actual:.6f} mm")

    def get_position(self) -> float:
        return self._dev.qPOS(self.axis)[self.axis]

    def disconnect(self):
        """Close connection but leave servo ON and stage at current position."""
        if self._dev:
            try:
                pos = self._dev.qPOS(self.axis)[self.axis]
                self.log.info(
                    f"Z stage staying at {pos:.4f} mm with servo ON."
                )
                self._dev.CloseConnection()
            finally:
                self._dev = None
            self.log.info("Z stage connection closed (servo left ON).")


# =============================================================================
# ACS CONTROLLER — via SPiiPlusPython
# =============================================================================

class ACSController:
    # ACSPL program state: bit 0 = 1 while running, 0 when stopped
    _RUNNING_BIT = 0x01

    def __init__(self, host: str, port: int, buffer_idx: int,
                 log: logging.Logger):
        self.host       = host
        self.port       = port
        self.buffer_idx = buffer_idx
        self.log        = log
        self._hcomm     = None

    def connect(self):
        port = sp.EthernetCommOption.ACSC_SOCKET_STREAM_PORT
        self.log.info(f"Connecting to ACS controller {self.host}:{port} ...")
        self._hcomm = sp.OpenCommEthernetTCP(self.host, port)
        if self._hcomm == -1:
            err = sp.GetLastError()
            raise ConnectionError(
                f"OpenCommEthernetTCP failed (error={err}). "
                f"Check: controller powered, IP={self.host} correct, MMI disconnected."
            )
        self.log.info(f"ACS controller connected (handle={self._hcomm}).")

    def _cmd(self, command: str):
        """Send a raw ACSPL terminal command string to the controller."""
        sp.Command(self._hcomm, command)

    def disconnect(self):
        if self._hcomm:
            sp.CloseComm(self._hcomm)
            self._hcomm = None
            self.log.info("ACS controller disconnected.")

    # ── scan control ──────────────────────────────────────────────────────────
    def _clear_faults(self):
        """Clear any axis faults before running the scan."""
        for ax_name in ["ACSC_AXIS_0", "ACSC_AXIS_1"]:
            ax = getattr(sp, ax_name)
            fault = sp.GetFault(self._hcomm, ax)
            if fault != 0:
                self.log.warning(
                    f"{ax_name} has fault {fault} — clearing before scan."
                )
                sp.FaultClear(self._hcomm, ax)
                time.sleep(0.2)
                fault_after = sp.GetFault(self._hcomm, ax)
                if fault_after != 0:
                    self.log.error(
                        f"{ax_name} fault {fault_after} could not be cleared. "
                        f"Check axis limits and hardware."
                    )
                else:
                    self.log.info(f"{ax_name} fault cleared.")

    def run_scan(self, prg_path: str):
        """Clear axis faults then run ACSPL buffer via terminal command #NX."""
        self._clear_faults()
        cmd = f"#{self.buffer_idx}X"
        self.log.info(f"Running ACSPL buffer {self.buffer_idx} via command: {cmd}")
        self._cmd(cmd)
        self.log.info("ACSPL buffer started.")

    def wait_for_scan(self, timeout_s: float) -> bool:
        """
        Poll GetProgramState until buffer stops.
        state=3 = running (compiled+run), state=1 = stopped (compiled only).
        """
        buf_const = getattr(sp, f"ACSC_BUFFER_{self.buffer_idx}")
        self.log.info(
            f"Waiting for ACSPL buffer {self.buffer_idx} "
            f"(timeout={timeout_s} s) ..."
        )
        deadline = time.monotonic() + timeout_s
        last_log = time.monotonic()
        while time.monotonic() < deadline:
            state = sp.GetProgramState(self._hcomm, buf_const)
            now = time.monotonic()
            if now - last_log >= 5.0:
                self.log.debug(f"  buffer {self.buffer_idx} state={state}")
                last_log = now
            if isinstance(state, int) and state != 3:
                self.log.info(f"ACSPL buffer {self.buffer_idx} finished (state={state}).")
                return True
            time.sleep(0.01)
        self.log.error(f"ACSPL buffer {self.buffer_idx} timed out after {timeout_s} s!")
        return False

    def home(self, timeout_s: float = 120.0):
        """Run buffer 0 to return XY stage to home position."""
        self.log.info("Running home buffer (buffer 0) ...")
        self._cmd("#0X")
        buf0 = sp.ACSC_BUFFER_0
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            state = sp.GetProgramState(self._hcomm, buf0)
            if isinstance(state, int) and state != 3:
                self.log.info(f"Home buffer finished (state={state}).")
                return
            time.sleep(0.2)
        self.log.warning("Home buffer timed out.")

    def stop_scan(self):
        """Emergency stop — halt the ACSPL scan buffer."""
        if self._hcomm:
            cmd = f"#{self.buffer_idx}S"
            self.log.warning(f"Stopping ACSPL buffer {self.buffer_idx}: {cmd}")
            self._cmd(cmd)


# =============================================================================
# BASLER CAMERA + FRAME GRABBER  (pypylon)
# =============================================================================

class BaslerCamera:

    _MISSING_S = 5.0     # layer count known but strips are missing: give up this long after the scan ended

    def __init__(self, serial: str, mcf_file: Optional[str],
                 camera_file: Optional[str], experiment_root: str,
                 strips_per_layer: int, log: logging.Logger):
        self.serial          = serial
        self.mcf_file        = mcf_file
        self.camera_file     = camera_file
        self.experiment_root = experiment_root
        self.expected        = strips_per_layer
        self.log             = log
        self._cam: Optional[pylon.InstantCamera] = None
        self._converter      = None
        self._thread: Optional[threading.Thread] = None
        self._stop           = threading.Event()
        self._subfolder      = ""
        self._folder         = ""
        self._count          = 0
        self._error: Optional[BaseException] = None

    def launch(self):
        """Load frame grabber config, open the camera, load camera settings."""
        if self.mcf_file:
            self._load_mcf(self.mcf_file)

        factory = pylon.TlFactory.GetInstance()
        info = next((d for d in factory.EnumerateDevices()
                     if d.GetSerialNumber() == self.serial), None)
        if info is None:
            raise RuntimeError(f"Basler camera {self.serial} not found.")

        self.log.info(f"Opening Basler camera {self.serial} ...")
        self._cam = pylon.InstantCamera(factory.CreateDevice(info))
        self._cam.Open()

        if self.camera_file:
            pylon.FeaturePersistence.Load(self.camera_file, self._cam.GetNodeMap(), True)
            self.log.info(f"Loaded camera settings: {self.camera_file}")

        self._cam.MaxNumBuffer.Value = 20  

        self._converter = pylon.ImageFormatConverter()
        self._converter.OutputPixelFormat = pylon.PixelType_Mono16   # 12-bit data stored in 16 bits

        self.log.info(
            f"Camera ready: {self._cam.PixelFormat.Value}  "
            f"{self._cam.Width.Value} x {self._cam.Height.Value}  "
            f"payload {self._cam.PayloadSize.Value} bytes"
        )

    def _load_mcf(self, mcf_file: str):
        """Load the frame grabber configuration through the interface module of Basler's GenTL producer."""
        tlf = pylon.TlFactory.GetInstance()
        tls = tlf.EnumerateTls()
        tl_info = next((t for t in tls if "ProducerCXP" in t.GetFileName()), None)
        if tl_info is None:
            raise RuntimeError("Basler CXP GenTL producer not found. Transport layers seen: "
                               + ", ".join(f"{t.GetFriendlyName()} ({t.GetFileName()})" for t in tls))
        with tlf.TransportLayer(tl_info) as tl:
            iface = tl.CreateInterface(tl.EnumerateInterfaces()[0])
            iface.Open()
            try:
                nodemap = iface.GetNodeMap()
                nodemap.GetNode("UserSetFile").SetValue(mcf_file)
                nodemap.GetNode("UserSetLoad").Execute()
                self.log.info(f"Loaded frame grabber config: {mcf_file}")
            finally:
                iface.Close()

    def start_slice(self, subfolder: str):
        """Finish the previous layer (instant if already saved), then arm the grabber for this one."""
        self.wait_saved()

        self._subfolder = subfolder
        self._folder    = os.path.join(self.experiment_root, subfolder)
        os.makedirs(self._folder, exist_ok=True)
        self._count = 0
        self._error = None
        self._stop.clear()

        self._cam.StartGrabbing(pylon.GrabStrategy_OneByOne)   # every image, in order
        self._thread = threading.Thread(target=self._grab_loop, daemon=True)
        self._thread.start()
        self.log.info(f"Camera grabber armed -> {self._folder}")

    def end_slice(self):
        """The XY scan is finished. Returns immediately; the save thread finishes the layer by itself."""
        self._stop.set()

    def wait_saved(self):
        """Wait until the current layer is completely saved, then stop the grabber."""
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(timeout=300)
        if self._thread.is_alive():
            self.log.error("Camera save thread did not finish within 300 s.")
        self._thread = None
        if self._cam is not None and self._cam.IsGrabbing():
            self._cam.StopGrabbing()
        want = f" of {self.expected}" if self.expected else ""
        self.log.info(f"Camera layer saved: {self._count}{want} strip(s) in {self._subfolder}")
        if self._error is not None:
            raise RuntimeError(f"Camera save thread failed: {self._error}")
        if self.expected and self._count != self.expected:
            self.log.warning(f"Expected {self.expected} strips but saved {self._count} - check triggers.")
        elif self._count == 0:
            self.log.warning("No strips were saved for this layer - check triggers and the .mcf image trigger mode.")

    def quit(self):
        """Stop everything and close the camera."""
        try:
            self.wait_saved()
        except Exception as exc:
            self.log.warning(f"Camera finish error: {exc}")
        if self._cam is not None:
            try:
                if self._cam.IsGrabbing():
                    self._cam.StopGrabbing()
                self._cam.Close()
            except Exception as exc:
                self.log.warning(f"Camera close error: {exc}")
            finally:
                self._cam = None
        self.log.info("Basler camera closed.")

    def _grab_loop(self):
        """Background thread: retrieve every strip, convert to 16 bit, save as .npy."""
        t_stop = None
        timed_out = False
        try:
            while self._cam.IsGrabbing():
                if self._stop.is_set():
                    if self.expected and self._count >= self.expected:
                        break                                   # all strips of this layer are saved: done at once
                    if t_stop is None:
                        t_stop = time.monotonic()
                    if timed_out and self._cam.NumReadyBuffers.Value == 0:
                        if not self.expected:
                            break                               # count unknown: scan ended and nothing more arrives
                        if time.monotonic() - t_stop > self._MISSING_S:
                            break                               # count known but strips are missing: stop waiting
                timed_out = False
                try:
                    with self._cam.RetrieveResult(10, pylon.TimeoutHandling_ThrowException) as res:
                        if res.GrabSucceeded():
                            image = self._converter.Convert(res).GetArray()
                            name  = f"{self._subfolder}_strip_{self._count:06d}.npy"
                            np.save(os.path.join(self._folder, name), image)
                            self._count += 1
                        else:
                            self.log.error(f"Grab failed: {res.ErrorCode} {res.ErrorDescription}")
                except genicam.TimeoutException:
                    timed_out = True                            
        except Exception as exc:
            self._error = exc
            self.log.exception("Basler grab loop failed")


# =============================================================================
# EXPERIMENT ORCHESTRATOR
# =============================================================================

class Experiment:
    def __init__(self, params: dict):
        p = params
        self.params = p

        ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.experiment_root = os.path.join(p["output_root"], ts)
        os.makedirs(self.experiment_root, exist_ok=True)

        # Logger writes into the experiment root
        self.log = _make_logger(self.experiment_root)
        self.log.info(f"Experiment folder: {self.experiment_root}")

        self.z = ZStage(
            axis     = "1",
            velocity = p["z_velocity"],
            serial   = p["z_serial"],
            log      = self.log,
        )
        self.acs = ACSController(
            host       = p["acs_host"],
            port       = p["acs_port"],
            buffer_idx = p["acs_buffer"],
            log        = self.log,
        )

        self.camera = BaslerCamera(
            serial          = p["camera_serial"],
            mcf_file        = p["mcf_file"],
            camera_file     = p["camera_file"],
            experiment_root = self.experiment_root,
            strips_per_layer= p["strips_per_layer"],
            log             = self.log,
        )

    def run(self):
        p = self.params
        self.log.info("=" * 60)
        self.log.info("EXPERIMENT START")
        self.log.info(f"Z positions ({len(p['z_positions'])}): {p['z_positions']}")
        self.log.info("=" * 60)

        try:
            self._connect()
            self._z_stack()
        except KeyboardInterrupt:
            self.log.warning("KeyboardInterrupt — aborting.")
            self._emergency_stop()
        except Exception:
            self.log.exception("Unhandled error — aborting.")
            self._emergency_stop()
        finally:
            self._disconnect()
            self.log.info("EXPERIMENT DONE")

    def _connect(self):
        self.log.info("Connecting hardware ...")
        self.z.connect()
        self.z.move_to(7.0)
        self.acs.connect()
        self.camera.launch()

    def _disconnect(self):
        self.log.info("Shutting down hardware ...")
        try:
            self.z.move_to(7.0)
        except Exception:
            pass
        try:
            self.acs.home()
        except Exception:
            pass
        for fn in [self.camera.quit, self.z.disconnect, self.acs.disconnect]:
            try:
                fn()
            except Exception:
                pass

    def _emergency_stop(self):
        try:
            self.acs.stop_scan()
        except Exception:
            pass
        try:
            self.camera.quit()
        except Exception:
            pass

    def _move_z(self, z_pos: float):
        self.log.info(f"Moving Z stage to {z_pos:.5f} mm ...")
        self.z.move_to(z_pos)
        if self.params["z_settle_s"] > 0:
            self.log.info(f"Settling {self.params['z_settle_s']} s ...")
            time.sleep(self.params["z_settle_s"])

    def _z_stack(self):
        p         = self.params
        positions = p["z_positions"]
        total     = len(positions)

        for idx, z_pos in enumerate(positions):
            self.log.info("-" * 60)
            self.log.info(f"Z slice {idx + 1} / {total}   ->   Z = {z_pos:.5f} mm")

            subfolder = f"z_{z_pos:+.5f}mm".replace("+", "")

            # 1. First layer only: go to its Z position.
            if idx == 0:
                self._move_z(z_pos)

            # 2. Arm the grabber. Waits only if the previous layer is still being saved.
            self.camera.start_slice(subfolder)

            # 3. Run ACSPL XY scan (XY motion + LCI line triggers)
            self.acs.run_scan(p["acspl_prg"])
            scan_ok = self.acs.wait_for_scan(p["xy_timeout_s"])

            # 4. Camera is done with this layer: tell it, then move Z straight away
            #    while the last strips are still being saved in the background.
            self.camera.end_slice()
            if idx + 1 < total:
                self._move_z(positions[idx + 1])

            if not scan_ok:
                self.log.error(
                    f"Slice {idx + 1}: XY scan timed out — "
                    "continuing to next Z position."
                )

        self.camera.wait_saved()        # last layer: wait until everything is on disk
        self.log.info("Z-stack complete.")


if __name__ == "__main__":
    params = collect_parameters()
    exp    = Experiment(params)
    exp.run()