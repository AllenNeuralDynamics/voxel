"""Hamamatsu camera driver using DCAM SDK."""

import time
from collections.abc import Mapping

import numpy as np
from rigup.interface import action, choice, failsafe, integer, number, stream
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

from .sdk.dcam import DCAM_IDSTR, DCAMERR, DCAMPROP_ATTR, Dcam, Dcamapi
from .sdk.dcamapi4 import DCAMCAP_TRANSFERINFO

DEFAULT_PIXEL_SIZE_UM = Vec2D(y=6.5, x=6.5)


def _unwrap[T](result: T | bool, default: T) -> T:
    """Unwrap DCAM SDK result that returns False on error."""
    return default if result is False else result  # type: ignore[return-value]


# Default property attributes for fallback
_DEFAULT_ATTR = DCAMPROP_ATTR()
_DEFAULT_ATTR.valuemin = 0.0
_DEFAULT_ATTR.valuemax = 1.0
_DEFAULT_ATTR.valuestep = 1.0

BUFFER_SIZE_MB = 2400

# DCAM property IDs
_PROPS = {
    "exposure_time": 0x001F0110,
    "sensor_mode": 0x00400210,
    "binning": 0x00401110,
    "readout_direction": 0x00400130,
    "trigger_active": 0x00100120,
    "trigger_mode": 0x00100210,
    "trigger_polarity": 0x00100220,
    "trigger_source": 0x00100110,
    "line_interval": 0x00403850,
    "image_width": 0x00420210,
    "image_height": 0x00420220,
    "subarray_hpos": 0x00402110,
    "subarray_hsize": 0x00402120,
    "subarray_vpos": 0x00402130,
    "subarray_vsize": 0x00402140,
    "subarray_mode": 0x00402150,
    "pixel_type": 0x00420270,
    "sensor_temperature": 0x00200310,
}

# Pixel format mapping: DCAM format -> Camera format
_DCAM_TO_PIXEL_FMT: dict[str, PixelFormat] = {
    "mono8": "MONO8",
    "mono12": "MONO12",
    "mono16": "MONO16",
}

_PIXEL_FMT_TO_DCAM: dict[PixelFormat, str] = {v: k for k, v in _DCAM_TO_PIXEL_FMT.items()}


@thread_safe_singleton
def _get_dcamapi() -> Dcamapi:
    return Dcamapi()


class HamamatsuCamera(AreaCamera):
    """DCAM camera selected by serial number. Capture runs continuously until stopped.
    Each frame read copies the latest ready buffer."""

    def __init__(
        self,
        device_id: str,
        serial: str,
        pixel_size_um: Vec2D | Mapping[str, float] = DEFAULT_PIXEL_SIZE_UM,
    ) -> None:
        super().__init__(device_id=device_id)

        self._serial = str(serial)
        self._pixel_size_um = Vec2D.parse(pixel_size_um)
        self._buffer_size_frames = 0
        self._dropped_frames = 0
        self._pre_frame_time = 0.0
        self._pre_frame_count = 0

        dcamapi = _get_dcamapi()
        if dcamapi.init() is False:
            raise RuntimeError(f"DCAM API init failed: {DCAMERR(dcamapi.lasterr()).name}")

        # Find and open camera by serial number
        self._dcam: Dcam | None = None
        self._cam_index = -1
        num_cams = dcamapi.get_devicecount()

        for i in range(num_cams):
            dcam = Dcam(i)
            cam_id = dcam.dev_getstring(DCAM_IDSTR.CAMERAID)
            if cam_id and cam_id.replace("S/N: ", "") == self._serial:
                self._dcam = dcam
                self._cam_index = i
                self._dcam.dev_open()
                break

        if self._dcam is None:
            raise ValueError(f"No camera found for S/N: {self._serial}")

        self._sensor_width = int(_unwrap(self._dcam.prop_getattr(_PROPS["image_width"]), _DEFAULT_ATTR).valuemax)
        self._sensor_height = int(_unwrap(self._dcam.prop_getattr(_PROPS["image_height"]), _DEFAULT_ATTR).valuemax)

        self._binning_options = self._query_binning_options()
        self._pixel_format_options = self._query_pixel_format_options()
        self._sensor_mode_options = self._query_sensor_mode_options()
        self._readout_direction_options = self._query_readout_direction_options()

        self.log.info(
            f"Initialized Hamamatsu camera: serial={serial}, sensor={self._sensor_width}x{self._sensor_height}",
        )

    @property
    def _cam(self) -> Dcam:
        """Get camera instance, raising if not initialized."""
        if self._dcam is None:
            raise RuntimeError("Camera not initialized")
        return self._dcam

    # ==================== Sensor Properties ====================

    @property
    def sensor(self) -> CameraSensor:
        return CameraSensor(pixel_um=self._pixel_size_um, size_px=IVec2D(y=self._sensor_height, x=self._sensor_width))

    # ==================== Pixel Format ====================

    @choice(options=lambda self: self._pixel_format_options)
    def pixel_format(self) -> PixelFormat:
        dcam_type = _unwrap(self._cam.prop_getvalue(_PROPS["pixel_type"]), 0.0)
        for dcam_name, pixel_fmt in _DCAM_TO_PIXEL_FMT.items():
            if dcam_name in self._pixel_type_map and self._pixel_type_map[dcam_name] == dcam_type:
                return pixel_fmt
        return "MONO16"

    @pixel_format.setter
    def pixel_format(self, pixel_format: str) -> None:
        if pixel_format not in self._pixel_format_options:
            raise ValueError(f"Invalid pixel format: {pixel_format}. Valid: {self._pixel_format_options}")

        dcam_name = _PIXEL_FMT_TO_DCAM.get(pixel_format, "mono16").lower()
        if dcam_name in self._pixel_type_map:
            self._cam.prop_setvalue(_PROPS["pixel_type"], self._pixel_type_map[dcam_name])
            self.log.debug(f"Pixel format set to {pixel_format}")

    # ==================== Binning ====================

    @integer(options=lambda self: self._binning_options)
    def binning(self) -> int:
        return int(_unwrap(self._cam.prop_getvalue(_PROPS["binning"]), 1.0))

    @binning.setter
    def binning(self, binning: int) -> None:
        if binning not in self._binning_options:
            raise ValueError(f"Invalid binning: {binning}. Valid: {self._binning_options}")
        self._cam.prop_setvalue(_PROPS["binning"], binning)
        self.log.debug(f"Binning set to {binning}x{binning}")

    # ==================== Exposure & Frame Rate ====================

    @number(
        minimum=lambda self: _unwrap(self._cam.prop_getattr(_PROPS["exposure_time"]), _DEFAULT_ATTR).valuemin * 1000,
        maximum=lambda self: _unwrap(self._cam.prop_getattr(_PROPS["exposure_time"]), _DEFAULT_ATTR).valuemax * 1000,
        step=0.001,
    )
    def exposure_time_ms(self) -> float:
        return _unwrap(self._cam.prop_getvalue(_PROPS["exposure_time"]), 0.01) * 1000  # s to ms

    @exposure_time_ms.setter
    def exposure_time_ms(self, exposure_time_ms: float) -> None:
        self._cam.prop_setvalue(_PROPS["exposure_time"], exposure_time_ms / 1000)  # ms to s
        self.log.debug(f"Exposure time set to {exposure_time_ms} ms")

    @number(minimum=0.1, maximum=1000.0, step=0.1)
    def frame_rate_hz(self) -> float:
        """Estimated from exposure, line interval, frame height, and sensor mode. Direct writes are ignored."""
        frame_time_ms = self._get_frame_time_ms()
        return 1000 / frame_time_ms if frame_time_ms > 0 else 0

    @frame_rate_hz.setter
    def frame_rate_hz(self, value: float) -> None:
        del value
        self.log.warning("Frame rate is controlled via line interval on Hamamatsu cameras")

    def _get_frame_time_ms(self) -> float:
        line_interval_us = _unwrap(self._cam.prop_getvalue(_PROPS["line_interval"]), 0.0) * 1e6
        frame_size = self.frame_size_px
        exposure_ms = self.exposure_time_ms

        sensor_mode = self._get_sensor_mode_name()
        if sensor_mode and "light sheet" in sensor_mode.lower():
            return (line_interval_us * frame_size.y) / 1000 + exposure_ms
        return (line_interval_us * frame_size.y / 2) / 1000 + exposure_ms

    # ==================== Sensor ROI ====================

    def _get_roi(self) -> AreaROI:
        # DCAM subarray properties are in sensor pixel coordinates
        return AreaROI(
            x=int(_unwrap(self._cam.prop_getvalue(_PROPS["subarray_hpos"]), 0.0)),
            y=int(_unwrap(self._cam.prop_getvalue(_PROPS["subarray_vpos"]), 0.0)),
            w=int(_unwrap(self._cam.prop_getvalue(_PROPS["subarray_hsize"]), float(self._sensor_width))),
            h=int(_unwrap(self._cam.prop_getvalue(_PROPS["subarray_vsize"]), float(self._sensor_height))),
        )

    def _set_roi(self, roi: AreaROI) -> None:
        # Reset offsets first to allow full size adjustment
        self._cam.prop_setvalue(_PROPS["subarray_hpos"], 0)
        self._cam.prop_setvalue(_PROPS["subarray_vpos"], 0)
        self._cam.prop_setvalue(_PROPS["subarray_hsize"], roi.w)
        self._cam.prop_setvalue(_PROPS["subarray_vsize"], roi.h)
        self._cam.prop_setvalue(_PROPS["subarray_hpos"], roi.x)
        self._cam.prop_setvalue(_PROPS["subarray_vpos"], roi.y)

    @property
    def roi_grid(self) -> ROIGrid:
        w_attr = _unwrap(self._cam.prop_getattr(_PROPS["image_width"]), _DEFAULT_ATTR)
        h_attr = _unwrap(self._cam.prop_getattr(_PROPS["image_height"]), _DEFAULT_ATTR)
        return ROIGrid(
            h=IntRange(
                min=int(w_attr.valuemin),
                max=self._sensor_width,
                step=int(w_attr.valuestep) if w_attr.valuestep > 0 else 4,
            ),
            v=IntRange(
                min=int(h_attr.valuemin),
                max=self._sensor_height,
                step=int(h_attr.valuestep) if h_attr.valuestep > 0 else 4,
            ),
        )

    # ==================== Sensor Mode ====================

    @choice(options=lambda self: list(self._sensor_mode_options.keys()))
    @stream(label="Sensor Mode", desc="Camera sensor readout mode.")
    def sensor_mode(self) -> str:
        return self._get_sensor_mode_name() or "area"

    @sensor_mode.setter
    def sensor_mode(self, mode: str) -> None:
        if mode not in self._sensor_mode_options:
            raise ValueError(f"Invalid sensor mode: {mode}. Valid: {list(self._sensor_mode_options.keys())}")
        self._cam.prop_setvalue(_PROPS["sensor_mode"], self._sensor_mode_options[mode])
        self.log.debug(f"Sensor mode set to {mode}")

    def _get_sensor_mode_name(self) -> str | None:
        mode_val = _unwrap(self._cam.prop_getvalue(_PROPS["sensor_mode"]), 0.0)
        for name, val in self._sensor_mode_options.items():
            if val == mode_val:
                return name
        return None

    # ==================== Stream Info ====================

    @property
    @stream("fast", label="Stream Info", desc="Acquisition state info or None if not streaming.")
    def stream_info(self) -> StreamInfo | None:
        try:
            cap_info = self._cam.cap_transferinfo()
            if cap_info is False or not isinstance(cap_info, DCAMCAP_TRANSFERINFO):
                return None

            post_time = time.time()
            frame_index = cap_info.nFrameCount
            out_buffer_size = frame_index - self._pre_frame_count
            in_buffer_size = self._buffer_size_frames - out_buffer_size

            if out_buffer_size > self._buffer_size_frames:
                self._dropped_frames += out_buffer_size - self._buffer_size_frames

            elapsed = post_time - self._pre_frame_time if self._pre_frame_time > 0 else 1
            frame_rate = out_buffer_size / elapsed if elapsed > 0 else 0
            data_rate = frame_rate * self.frame_size_mb

            self._pre_frame_time = post_time
            self._pre_frame_count = frame_index

            return StreamInfo(
                frame_index=frame_index,
                input_buffer_size=in_buffer_size,
                output_buffer_size=out_buffer_size,
                dropped_frames=self._dropped_frames,
                frame_rate_fps=frame_rate,
                data_rate_mbs=data_rate,
            )
        except Exception:
            return None

    # ==================== Trigger Configuration ====================

    def _configure_trigger_mode(self, mode: TriggerMode) -> None:
        if mode == TriggerMode.ON:
            self._cam.prop_setvalue(_PROPS["trigger_source"], 2)  # EXTERNAL
        else:
            self._cam.prop_setvalue(_PROPS["trigger_source"], 1)  # INTERNAL
        self.log.debug(f"Trigger mode set to {mode}")

    def _configure_trigger_polarity(self, polarity: TriggerPolarity) -> None:
        if polarity == TriggerPolarity.RISING_EDGE:
            self._cam.prop_setvalue(_PROPS["trigger_polarity"], 2)  # POSITIVE
        else:
            self._cam.prop_setvalue(_PROPS["trigger_polarity"], 1)  # NEGATIVE
        self.log.debug(f"Trigger polarity set to {polarity}")

    # ==================== Acquisition ====================

    def _allocate_buffer(self) -> None:
        bit_to_byte = 1 if self.pixel_format == "MONO8" else 2
        frame_size_mb = self.frame_size_px.x * self.frame_size_px.y * bit_to_byte / (1024**2)
        self._buffer_size_frames = round(BUFFER_SIZE_MB / frame_size_mb)
        self._cam.buf_alloc(self._buffer_size_frames)
        self.log.debug(f"Buffer set to {self._buffer_size_frames} frames")

    @action(label="Start", desc="Start acquiring frames from the camera.")
    def _start(self, frame_count: int | None = None) -> None:
        del frame_count  # unused - continuous acquisition
        self.log.info("Starting camera acquisition")
        self._dropped_frames = 0
        self._pre_frame_time = time.time()
        self._pre_frame_count = 0
        self._cam.cap_start()

    def _grab_frame(self, out: np.ndarray) -> None:
        timeout_ms = 1000

        try:
            if self._cam.wait_capevent_frameready(timeout_ms) is not False:
                image = self._cam.buf_getlastframedata()
                if image is not False:
                    np.copyto(out, image, casting="no")
                    return
        except Exception as exc:
            raise RuntimeError("Failed to grab Hamamatsu frame") from exc
        raise RuntimeError("Timed out waiting for a Hamamatsu frame")

    @failsafe(label="Stop", desc="Stop the camera acquisition.")
    def stop(self) -> None:
        self.log.info("Stopping camera acquisition")
        self._cam.cap_stop()

    def _free_buffer(self) -> None:
        self._cam.buf_release()
        self.log.info("Camera buffers released")

    # ==================== Temperature ====================

    @property
    @stream("slow", label="Sensor Temperature", units="°C", desc="Temperature of the sensor.")
    def sensor_temperature_c(self) -> float:
        return _unwrap(self._cam.prop_getvalue(_PROPS["sensor_temperature"]), 0.0)

    # ==================== Line Interval ====================

    @number(
        minimum=lambda self: _unwrap(self._cam.prop_getattr(_PROPS["line_interval"]), _DEFAULT_ATTR).valuemin * 1e6,
        maximum=lambda self: _unwrap(self._cam.prop_getattr(_PROPS["line_interval"]), _DEFAULT_ATTR).valuemax * 1e6,
        step=0.01,
    )
    @stream(label="Line Interval", units="µs", desc="Internal line interval for rolling shutter.")
    def line_interval_us(self) -> float:
        return _unwrap(self._cam.prop_getvalue(_PROPS["line_interval"]), 0.0) * 1e6

    @line_interval_us.setter
    def line_interval_us(self, line_interval_us: float) -> None:
        self._cam.prop_setvalue(_PROPS["line_interval"], line_interval_us / 1e6)
        self.log.debug(f"Line interval set to {line_interval_us} µs")

    # ==================== Lifecycle ====================

    def dispose(self) -> None:
        self.log.info("Closing Hamamatsu camera")
        if self._dcam and self._dcam.is_opened():
            self._dcam.dev_close()
            _get_dcamapi().uninit()

    # ==================== Internal Methods ====================

    def _query_binning_options(self) -> list[int]:
        available: list[int] = []

        try:
            attr = _unwrap(self._cam.prop_getattr(_PROPS["binning"]), _DEFAULT_ATTR)
            min_val = int(attr.valuemin)
            max_val = int(attr.valuemax)

            for val in range(min_val, max_val + 1):
                text = _unwrap(self._cam.prop_getvaluetext(_PROPS["binning"], val), "")
                if text:
                    available.append(val)
        except Exception:
            self.log.debug("Failed to query binning options")

        return available or [1]

    def _query_pixel_format_options(self) -> list[PixelFormat]:
        available: list[PixelFormat] = []
        self._pixel_type_map: dict[str, int] = {}

        try:
            attr = _unwrap(self._cam.prop_getattr(_PROPS["pixel_type"]), _DEFAULT_ATTR)
            min_val = int(attr.valuemin)
            max_val = int(attr.valuemax)

            for val in range(min_val, max_val + 1):
                text = _unwrap(self._cam.prop_getvaluetext(_PROPS["pixel_type"], val), "")
                if text:
                    dcam_name = text.lower()
                    self._pixel_type_map[dcam_name] = val
                    if dcam_name in _DCAM_TO_PIXEL_FMT:
                        available.append(_DCAM_TO_PIXEL_FMT[dcam_name])
        except Exception:
            self.log.debug("Failed to query pixel format options")

        return available or ["MONO16"]

    def _query_sensor_mode_options(self) -> dict[str, int]:
        options: dict[str, int] = {}

        try:
            attr = _unwrap(self._cam.prop_getattr(_PROPS["sensor_mode"]), _DEFAULT_ATTR)
            min_val = int(attr.valuemin)
            max_val = int(attr.valuemax)

            for val in range(min_val, max_val + 1):
                text = _unwrap(self._cam.prop_getvaluetext(_PROPS["sensor_mode"], val), "")
                if text:
                    options[text.lower()] = val
        except Exception:
            self.log.debug("Failed to query sensor mode options")

        return options or {"area": 1}

    def _query_readout_direction_options(self) -> dict[str, int]:
        options: dict[str, int] = {}

        try:
            attr = _unwrap(self._cam.prop_getattr(_PROPS["readout_direction"]), _DEFAULT_ATTR)
            min_val = int(attr.valuemin)
            max_val = int(attr.valuemax)

            for val in range(min_val, max_val + 1):
                text = _unwrap(self._cam.prop_getvaluetext(_PROPS["readout_direction"], val), "")
                if text:
                    options[text.lower()] = val
        except Exception:
            self.log.debug("Failed to query readout direction options")

        return options or {"forward": 1}
