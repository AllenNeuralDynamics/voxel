"""Hamamatsu DCAM camera driver (DCAM-API 4)."""

import logging
import math
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, cast, final

import numpy as np
from rigup.interface import action, choice, fact, failsafe, integer, number, stream
from vxl_drivers.utils import thread_safe_singleton
from vxlib.vector import IVec2D, Vec2D

from vxl.devices.camera import (
    AreaCamera,
    AreaROI,
    CameraSensor,
    IntRange,
    PixelFormat,
    ROIGrid,
    StreamInfo,
    TriggerMode,
    TriggerPolarity,
)

from .sdk.dcam import Dcam, DCAMError, enumerate_devices, load
from .sdk.dcamapi import DCAMERR
from .sdk.features import DcamFeatures
from .sdk.ring import FrameRing

PIXEL_FORMATS: dict[str, PixelFormat] = {"MONO8": "MONO8", "MONO12": "MONO12", "MONO16": "MONO16"}
# DCAM refuses these while a buffer is allocated (NOTSTABLE): the driver releases its ring and retries
NEEDS_UNSTABLE = (DCAMERR.NOTSTABLE, DCAMERR.NOTREADY)


@thread_safe_singleton
def get_dcam_singleton(dcamapi_dll: str | None = None) -> list[dict[str, str]]:
    # dcamapi_init fixes the camera list for the process; dcamapi_uninit would close every open camera
    load(dcamapi_dll)
    return enumerate_devices()


@dataclass
class HamamatsuDevice:
    cam: Dcam
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("HamamatsuDevice"))
    lock: threading.RLock = field(default_factory=threading.RLock)
    on_unstable: Callable[[], None] | None = None  # releases the capture buffer so a setting can change

    def fetch_remote[T](self, feature: str, dtype: type[T]) -> T:
        """Read a DCAM property by name. As in EGrabber, ``NAME.Min``/``NAME.Max``/``NAME.Inc`` read its
        limits and ``@ee NAME`` the value texts a mode property offers now."""
        entries = feature.startswith("@ee ")
        name, limit = feature.removeprefix("@ee "), ""
        if name.endswith((".Min", ".Max", ".Inc")):
            name, limit = name[:-4], name[-3:]
        with self.lock:
            try:
                if entries:
                    value: Any = list(self.cam.entries(name))
                elif limit:
                    p = self.cam.prop(name)
                    value = dtype({"Min": p.min, "Max": p.max, "Inc": p.step}[limit])  # type: ignore[call-arg]
                else:
                    value = dtype(self.cam.get(name))  # type: ignore[call-arg]
            except DCAMError as e:
                raise ValueError(f"{name} is not available in the current camera mode: {e}") from e
        return cast("T", value)

    def set_remote(self, feature: str, value: Any) -> Any:
        """Write a DCAM property and return the value the camera kept."""
        with self.lock:
            try:
                p = self.cam.prop(feature)
            except DCAMError as e:
                raise ValueError(f"{feature} is not available on this camera: {e}") from e
            if not p.writable:
                raise ValueError(f"{feature} is not writable now")
            try:
                kept = self.cam.set(feature, value)
            except DCAMError as e:
                if e.code not in NEEDS_UNSTABLE or self.on_unstable is None:
                    raise ValueError(f"Failed to set {feature}={value!r}: {e}") from e
                self.on_unstable()  # this setting can only change with no capture buffer allocated
                try:
                    kept = self.cam.set(feature, value)
                except DCAMError as e2:
                    raise ValueError(f"Failed to set {feature}={value!r}: {e2}") from e2
        self.logger.debug("%s <- %r (kept %r)", feature, value, kept)
        return kept


def fetch_devices(dcamapi_dll: str | None = None) -> dict[str, dict[str, str]]:
    """Cameras DCAM found, by serial number (index, model, bus, versions)."""
    return {d["serial"]: d for d in get_dcam_singleton(dcamapi_dll)}


def get_dev_by_serial(serial_number: str, dcamapi_dll: str | None = None) -> "HamamatsuDevice":
    devices = fetch_devices(dcamapi_dll)
    if serial_number not in devices:
        err = f"Serial number {serial_number} not found. Available devices: {list(devices.keys())}"
        raise RuntimeError(err)
    return HamamatsuDevice(cam=Dcam(int(devices[serial_number]["index"])))


@dataclass
class Binning:
    raw: str = "1x1"
    raw_options: list[str] = field(default_factory=lambda: ["1x1"])

    @property
    def value(self) -> int:
        return self.parse_str(self.raw)

    @property
    def options(self) -> list[int]:
        return sorted({self.parse_str(b) for b in self.raw_options})

    @staticmethod
    def parse_str(binning_str: str) -> int:
        """DCAM BINNING value text: ``"2x2"`` -> 2 (``"2"`` when the camera has no value text)."""
        try:
            return int(binning_str.split("x", maxsplit=1)[0])
        except (ValueError, AttributeError) as e:
            err_msg = f"Invalid binning string: {binning_str}"
            raise ValueError(err_msg) from e


@dataclass
class MinMaxIncProp:
    val: float
    min: float
    max: float
    inc: float = 1.0


@dataclass
class MinMaxProp:
    val: float
    min: float
    max: float


@dataclass
class ExposureTime(MinMaxIncProp):
    pass


@final
class HamamatsuCamera(AreaCamera, DcamFeatures):
    """Hamamatsu sCMOS cameras through DCAM-API 4 (tested: ORCA-Flash4.0 V3 C13440-20CU over USB3). Every other
    DCAM property is a generated property from ``DcamFeatures`` (sdk/features.py)."""

    BUFFER_SIZE_MB = 2048  # DCAM capture ring
    UNPACK_THREADS = 4  # numba threads for the MONO12 unpack (more threads spin more cores)

    def __init__(
        self,
        device_id: str,
        serial: str,
        pixel_size_um: Vec2D | Mapping[str, float] | None = None,
        dcamapi_dll: str | None = None,
    ):
        super().__init__(device_id=device_id)
        self._dev = get_dev_by_serial(str(serial), dcamapi_dll)
        self._dev.on_unstable = self._release_ring

        # cache static properties
        self._sensor_size_px: IVec2D = self._query_sensor_size_px()
        self._sensor = CameraSensor(pixel_um=self._query_pixel_size_um(pixel_size_um), size_px=self._sensor_size_px)
        self._trigger_source_opts = self._query_trigger_sources()

        # acquisition state
        self._ring: FrameRing | None = None
        self._hardware_trigger_source = "EXTERNAL"
        self._capturing = False
        self._frame_count: int | None = None
        self._t_start = 0.0

        # TRIGGER SOURCE persists in the camera between sessions; start from free-run
        if self._dev.fetch_remote("TRIGGER SOURCE", str) != "INTERNAL":
            self._dev.set_remote("TRIGGER SOURCE", "INTERNAL")

        # constrained properties
        self._binning = Binning()
        self._roi = AreaROI(x=0, y=0, w=self._sensor_size_px.x, h=self._sensor_size_px.y)
        self._pixel_format: PixelFormat = "MONO16"
        self._pixel_format_options: list[PixelFormat] = ["MONO16"]
        self._exposure_ms = ExposureTime(min=float("-inf"), max=float("inf"), val=10.0)
        self._frame_rate_hz = MinMaxProp(min=0.0, max=100.0, val=40.0)
        self._refresh_binning_info()
        self._refresh_exposure_ms()
        self.log.info(
            "Opened %s S/N %s on %s (%dx%d px)",
            self._dev.cam.string_info("MODEL"),
            serial,
            self._dev.cam.string_info("BUS"),
            self._sensor_size_px.x,
            self._sensor_size_px.y,
        )

    @property
    def sensor(self) -> CameraSensor:
        return self._sensor

    # options cached with the value: base grab_frame reads pixel_format and binning (with their limits) every frame
    @choice(options=lambda self: self._pixel_format_options)
    def pixel_format(self) -> PixelFormat:
        return self._pixel_format

    @pixel_format.setter
    def pixel_format(self, pixel_format: str) -> None:
        self._dev.set_remote("IMAGE PIXEL TYPE", pixel_format.upper())
        self._refresh_binning_info()
        self._refresh_exposure_ms()
        self.log.info("Set pixel format to %s", self._pixel_format)

    @integer(options=lambda self: self._binning.options)
    def binning(self) -> int:
        return self._binning.value

    @binning.setter
    def binning(self, binning: int) -> None:
        # the options follow the sensor mode (PROGRESSIVE offers 1x1 only), so read them now
        raw = next((b for b in self._query_binning_options() if Binning.parse_str(b) == int(binning)), None)
        if raw is None:
            raise ValueError(f"Invalid binning {binning}; valid options are {self._binning.options}")
        try:
            self._dev.set_remote(feature="BINNING", value=raw)
            self.log.info("Set binning to %dx%d", binning, binning)
        except ValueError:
            self.log.exception("Failed to set binning")
        finally:
            self._refresh_binning_info()
            self._refresh_exposure_ms()

    @number(
        minimum=lambda self: self._exposure_ms.min,
        maximum=lambda self: self._exposure_ms.max,
        step=lambda self: self._exposure_ms.inc,  # DCAM's step (10 ns); the camera rounds further
    )
    def exposure_time_ms(self) -> float:
        return self._dev.fetch_remote(feature="EXPOSURE TIME", dtype=float) * 1000

    @exposure_time_ms.setter
    def exposure_time_ms(self, exposure_time_ms: float) -> None:
        self._dev.set_remote(feature="EXPOSURE TIME", value=exposure_time_ms / 1000)
        self._refresh_exposure_ms()
        self.log.info("Set exposure time to %s ms", self._exposure_ms.val)

    @number(
        minimum=lambda self: self._frame_rate_hz.min,
        maximum=lambda self: self._frame_rate_hz.max,
    )
    def frame_rate_hz(self) -> float:
        return self._dev.fetch_remote(feature="INTERNAL FRAME RATE", dtype=float)

    @frame_rate_hz.setter
    def frame_rate_hz(self, value: float) -> None:
        # writable only in PROGRESSIVE / DUAL LIGHT SHEET; in AREA mode the exposure sets the frame rate
        self._dev.set_remote(feature="INTERNAL FRAME RATE", value=value)
        self._refresh_exposure_ms()
        self.log.info("Set frame rate to %s Hz", self._frame_rate_hz.val)

    @property
    def stream_info(self) -> StreamInfo | None:
        if not self._capturing or self._ring is None:
            return None
        ring = self._ring
        with suppress(DCAMError):
            ring.poll()
        elapsed = time.perf_counter() - self._t_start
        frame_rate = ring.r / elapsed if elapsed > 0 else 0.0
        return StreamInfo(
            frame_index=ring.r,
            input_buffer_size=ring.slots - ring.backlog(),
            output_buffer_size=ring.backlog(),
            dropped_frames=ring.overflow + ring.missed,
            data_rate_mbs=frame_rate * self.frame_size_mb,
            frame_rate_fps=frame_rate,
        )

    # ==================== Sensor ROI ====================

    def _get_roi(self) -> AreaROI:
        # cached: base grab_frame reads frame_size_px (and so the ROI) on every frame
        return self._roi

    def _set_roi(self, roi: AreaROI) -> None:
        # SUBARRAY values are in sensor pixels at any binning and apply only with SUBARRAY MODE ON; with the
        # mode OFF they are not cross-checked, so set them there and switch the mode on last
        self._dev.set_remote("SUBARRAY MODE", "OFF")
        self._dev.set_remote("SUBARRAY HPOS", 0)
        self._dev.set_remote("SUBARRAY VPOS", 0)
        self._dev.set_remote("SUBARRAY HSIZE", roi.w)
        self._dev.set_remote("SUBARRAY VSIZE", roi.h)
        self._dev.set_remote("SUBARRAY HPOS", roi.x)
        self._dev.set_remote("SUBARRAY VPOS", roi.y)
        if (roi.w, roi.h) != (self._sensor_size_px.x, self._sensor_size_px.y):
            self._dev.set_remote("SUBARRAY MODE", "ON")
        self._refresh_binning_info()
        self._refresh_exposure_ms()

    @property
    def roi_grid(self) -> ROIGrid:
        return ROIGrid(
            h=IntRange(
                min=self._dev.fetch_remote("SUBARRAY HSIZE.Min", int),
                max=self._sensor_size_px.x,
                step=max(1, self._dev.fetch_remote("SUBARRAY HSIZE.Inc", int)),
            ),
            v=IntRange(
                min=self._dev.fetch_remote("SUBARRAY VSIZE.Min", int),
                max=self._sensor_size_px.y,
                step=max(1, self._dev.fetch_remote("SUBARRAY VSIZE.Inc", int)),
            ),
        )

    # ==================== Hamamatsu-specific properties ====================

    @choice(options=lambda self: sorted(self._trigger_source_opts - {"INTERNAL"}))
    @stream(label="Hardware Trigger Source", desc="DCAM TRIGGER SOURCE used for TriggerMode.ON.")
    def hardware_trigger_source(self) -> str:
        return self._hardware_trigger_source

    @hardware_trigger_source.setter
    def hardware_trigger_source(self, hardware_trigger_source: str) -> None:
        self._hardware_trigger_source = hardware_trigger_source

    @property
    @stream("slow", label="Sensor Temperature", units="°C", desc="Temperature of the sensor.")
    def sensor_temperature_c(self) -> float:
        return self._dev.fetch_remote("SENSOR TEMPERATURE", float)

    @property
    @fact(label="Model", desc="Camera model and series.")
    def model(self) -> str:
        return f"{self._dev.cam.string_info('CAMERA_SERIESNAME')} ({self._dev.cam.string_info('MODEL')})"

    @property
    @fact(label="Versions", desc="Camera firmware, driver, DCAM module and DCAM-API versions; bus.")
    def versions(self) -> dict[str, str]:
        keys = ("CAMERAVERSION", "DRIVERVERSION", "MODULEVERSION", "DCAMAPIVERSION", "BUS")
        return {k.lower(): self._dev.cam.string_info(k) or "" for k in keys}

    @action(label="Software Trigger", desc="Fire one software trigger (hardware_trigger_source = SOFTWARE).")
    def software_trigger(self) -> None:
        self._dev.cam.fire_trigger()

    def _configure_trigger_mode(self, mode: TriggerMode) -> None:
        curr = self._dev.fetch_remote("TRIGGER SOURCE", str)
        new = "INTERNAL" if mode == TriggerMode.OFF else self._hardware_trigger_source
        if curr != new:
            self._dev.set_remote("TRIGGER SOURCE", new)

    def _configure_trigger_polarity(self, polarity: TriggerPolarity) -> None:
        with suppress(ValueError):  # not writable on every camera / mode
            match polarity:
                case TriggerPolarity.RISING_EDGE:
                    self._dev.set_remote("TRIGGER POLARITY", "POSITIVE")
                case TriggerPolarity.FALLING_EDGE:
                    self._dev.set_remote("TRIGGER POLARITY", "NEGATIVE")

    def _allocate_buffer(self) -> None:
        """Prepare the camera to acquire images.

        BUFFER_SIZE_MB of RAM is allocated by DCAM as its capture ring (see sdk/ring.py), sized from the
        buffer frame bytes of the current settings. Settings that change the frame layout (binning, ROI,
        pixel format, sensor mode) can only change with no buffer allocated; the driver releases the ring
        for them and ``_start`` allocates it again.
        :raises RuntimeError: If the camera preparation fails.
        """
        if self._dev.fetch_remote("NUMBER OF VIEW", int) > 1:
            mode = self._dev.fetch_remote("SENSOR MODE", str)
            raise RuntimeError(f"SENSOR MODE {mode} delivers several views per frame; the driver supports one")
        frame_bytes = self._dev.fetch_remote("BUFFER FRAMEBYTES", int)
        num_frames = max(2, round(self.BUFFER_SIZE_MB / (frame_bytes / 1e6)))
        if self._ring is not None:
            self._ring.release()
        self._ring = FrameRing(self._dev.cam, num_frames, unpack_threads=self.UNPACK_THREADS)
        try:
            self._ring.alloc()
        except DCAMError as e:
            self._ring = None
            raise RuntimeError(f"DCAM could not allocate {num_frames} frames: {e}") from e
        self.log.info("Prepared camera with buffer for %s frames", num_frames)

    def _release_ring(self) -> None:
        """Free the DCAM buffer (capture stopped) so a setting that changes the frame layout can be written."""
        if self._capturing:
            raise ValueError("Stop the camera before changing a setting that changes the frame layout")
        if self._ring is not None:
            self._ring.release()
        self._buffer_allocated = False

    def _start(self, frame_count: int | None = None) -> None:
        """Start the camera to acquire a certain number of frames.

        If frame number is not specified, acquires infinitely until stopped.
        DCAM has no frame-count capture. The driver stops after the requested frames or at the first detected gap.
        """
        if self._ring is None or not self._ring.allocated:
            self.allocate_buffer()  # a setting released the buffer since allocation
        ring = cast("FrameRing", self._ring)
        ring.reset(self._dev.fetch_remote("BUFFER PIXEL TYPE", str))
        image = (self._dev.fetch_remote("IMAGE HEIGHT", int), self._dev.fetch_remote("IMAGE WIDTH", int))
        if image != (self.frame_size_px.y, self.frame_size_px.x):
            raise RuntimeError(f"camera image {image} does not match the frame size {self.frame_size_px}")

        self._dev.cam.start()
        self._frame_count = frame_count
        self._capturing = True
        self._t_start = time.perf_counter()
        self.log.info("Camera started. Requesting %s frames ...", frame_count or "infinite")

    def _grab_frame(self, out: np.ndarray) -> None:
        """Copy the oldest frame in the ring directly into the caller-owned destination."""
        ring = self._ring
        if ring is None or not self._capturing:
            raise RuntimeError("Hamamatsu camera is not capturing")
        frame_time_ms = math.ceil(1000 / max(self._frame_rate_hz.val, 1e-3))
        timeout_ms = frame_time_ms * ring.slots * 2

        timeout_ms = max(2000, timeout_ms)

        ring.pop(out, timeout_ms / 1000, lambda: self._capturing)
        if self._frame_count:
            if ring.overflow or ring.missed:
                # A failed grab aborts the writer's current plane.
                self.stop()
                raise RuntimeError(
                    f"Incomplete Hamamatsu capture: {ring.overflow} overwritten, {ring.missed} missed before host"
                )
            if ring.r >= self._frame_count:
                self.stop()

    @failsafe(label="Stop", desc="Stop the camera acquisition.")
    def stop(self) -> None:
        """Stop the camera from acquiring frames."""
        if not self._capturing:
            return
        self._dev.cam.abort_wait()
        self._dev.cam.stop()
        self._capturing = False
        if self._ring is not None:
            self.log.info(
                "Camera stopped after %s frames. %s overwritten, %s missed before host.",
                self._ring.r,
                self._ring.overflow,
                self._ring.missed,
            )

    def _free_buffer(self) -> None:
        """Release camera capture buffers."""
        if not self._buffer_allocated:
            return
        try:
            if self._ring is not None:
                self._ring.release()
            self.log.info("Camera buffers released.")
        except Exception:
            self.log.exception("Failed to release camera buffers")

    def _refresh_binning_info(self) -> None:
        """Cache binning, ROI and pixel format with their options: base grab_frame reads them on every frame."""
        raw = self._dev.fetch_remote("BINNING", str)
        self._binning = Binning(raw=raw, raw_options=self._query_binning_options())

        # SUBARRAY is in sensor pixels at any binning; with SUBARRAY MODE OFF the full sensor is read
        if self._dev.fetch_remote("SUBARRAY MODE", str) == "ON":
            self._roi = AreaROI(
                x=self._dev.fetch_remote("SUBARRAY HPOS", int),
                y=self._dev.fetch_remote("SUBARRAY VPOS", int),
                w=self._dev.fetch_remote("SUBARRAY HSIZE", int),
                h=self._dev.fetch_remote("SUBARRAY VSIZE", int),
            )
        else:
            self._roi = AreaROI(x=0, y=0, w=self._sensor_size_px.x, h=self._sensor_size_px.y)
        self._pixel_format = PIXEL_FORMATS.get(self._dev.fetch_remote("IMAGE PIXEL TYPE", str), "MONO16")
        entries = self._dev.fetch_remote("@ee IMAGE PIXEL TYPE", list)
        self._pixel_format_options = [PIXEL_FORMATS[p] for p in entries if p in PIXEL_FORMATS] or ["MONO16"]

    def _refresh_exposure_ms(self) -> None:
        min_exp = self._dev.fetch_remote("EXPOSURE TIME.Min", float)
        max_exp = self._dev.fetch_remote("EXPOSURE TIME.Max", float)
        cur_exp = self._dev.fetch_remote("EXPOSURE TIME", float)
        inc = self._dev.fetch_remote("EXPOSURE TIME.Inc", float)
        self._exposure_ms = ExposureTime(min=min_exp * 1000, max=max_exp * 1000, val=cur_exp * 1000, inc=inc * 1000)
        self._frame_rate_hz = MinMaxProp(
            min=self._dev.fetch_remote("INTERNAL FRAME RATE.Min", float),
            max=self._dev.fetch_remote("INTERNAL FRAME RATE.Max", float),
            val=self._dev.fetch_remote("INTERNAL FRAME RATE", float),
        )

    def _query_sensor_size_px(self) -> IVec2D:
        try:
            x = self._dev.fetch_remote(feature="IMAGE DETECTOR PIXEL NUM HORZ", dtype=int)
            y = self._dev.fetch_remote(feature="IMAGE DETECTOR PIXEL NUM VERT", dtype=int)
        except ValueError:  # older cameras: the subarray limits
            x = self._dev.fetch_remote(feature="SUBARRAY HSIZE.Max", dtype=int)
            y = self._dev.fetch_remote(feature="SUBARRAY VSIZE.Max", dtype=int)
        return IVec2D(y=y, x=x)

    def _query_pixel_size_um(self, pixel_size_um: Vec2D | Mapping[str, float] | None) -> Vec2D:
        if pixel_size_um is not None:
            return Vec2D.parse(pixel_size_um)
        try:
            return Vec2D(
                y=self._dev.fetch_remote("IMAGE DETECTOR PIXEL HEIGHT", float),
                x=self._dev.fetch_remote("IMAGE DETECTOR PIXEL WIDTH", float),
            )
        except ValueError as e:
            raise ValueError("The camera does not report its pixel size; pass pixel_size_um") from e

    def _query_trigger_sources(self) -> set[str]:
        """Query the trigger sources the camera offers (DCAM lists only accepted values)."""
        return set(self._dev.fetch_remote("@ee TRIGGER SOURCE", list)) or {"INTERNAL"}

    def _query_binning_options(self) -> list[str]:
        """The binning value texts the camera offers in its current sensor mode."""
        return self._dev.fetch_remote("@ee BINNING", list) or ["1x1"]

    def dispose(self) -> None:
        try:
            self.stop()
            self.free_buffer()
        finally:
            self._dev.cam.close()
            self._capturing = False
            self._buffer_allocated = False
            self._ring = None
