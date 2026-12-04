"""Declarative table of the DCAM properties exposed as Voxel (rigup) properties.

Every property the ORCA-Flash4.0 V3 (C13440-20CU) reports through ``dcamprop_getnextid`` (94 with the
three output-trigger array elements, the same set in every sensor mode) is listed here, except those
mapped onto the Voxel ``AreaCamera`` API in ``hamamatsu.py``, which keep Voxel's names and units:
EXPOSURE TIME, INTERNAL FRAME RATE, BINNING, SUBARRAY HPOS/HSIZE/VPOS/VSIZE/MODE, IMAGE PIXEL TYPE,
TRIGGER SOURCE, TRIGGER POLARITY, SENSOR TEMPERATURE, IMAGE DETECTOR PIXEL WIDTH/HEIGHT/NUM HORZ/NUM VERT.

Other DCAM cameras report other subsets; a listed property the connected camera lacks raises
``ValueError`` when read. Access is dynamic (READOUT DIRECTION is read-only in AREA mode, INTERNAL LINE
INTERVAL is writable only in PROGRESSIVE and DUAL LIGHT SHEET), so it is checked at call time. Mode
properties read and write their DCAM value text (``"EXTERNAL"``); values in seconds are exposed in ms
(``*_ms``) and the line interval in µs.

Each property is a rigup ``@stream``: the ones marked ``stream="normal"`` are polled at the normal tier, the rest
at the slow tier. ``DcamFeatures`` carries them all; ``HamamatsuCamera`` inherits it, so rigup reads them with the
rest of the camera's interface and runs them on the device thread.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from rigup.interface import StreamTier, choice, integer, number, stream

if TYPE_CHECKING:
    from ..hamamatsu import HamamatsuCamera

Kind = Literal["enum", "int", "float"]
MS = 1e3  # DCAM seconds -> ms
US = 1e6  # DCAM seconds -> µs


@dataclass(frozen=True)
class Feature:
    node: str  # DCAM property name, as dcamprop_getname reports it
    attr: str  # Python attribute name on HamamatsuCamera
    label: str
    kind: Kind
    units: str | None = None
    scale: float = 1.0  # exposed value = DCAM value * scale
    writable: bool = True  # False: exposed read-only (the camera never allows writes)
    desc: str | None = None
    stream: StreamTier = "slow"  # the rigup tier the controller polls it at


F = Feature


def _output_trigger(k: int) -> tuple[Feature, ...]:
    n, a, lab = f"OUTPUT TRIGGER {{}}[{k}]", f"output_trigger_{k + 1}_{{}}", f"Output Trigger {k + 1} {{}}"
    return (
        F(n.format("SOURCE"), a.format("source"), lab.format("Source"), "enum", desc="Event the output follows."),
        F(n.format("POLARITY"), a.format("polarity"), lab.format("Polarity"), "enum"),
        F(n.format("ACTIVE"), a.format("active"), lab.format("Active"), "enum", writable=False),
        F(n.format("DELAY"), a.format("delay_ms"), lab.format("Delay"), "float", "ms", MS),
        F(n.format("PERIOD"), a.format("period_ms"), lab.format("Period"), "float", "ms", MS),
        F(n.format("KIND"), a.format("kind"), lab.format("Kind"), "enum", desc="LOW, EXPOSURE, PROGRAMABLE, ..."),
        F(n.format("BASE SENSOR"), a.format("base_sensor"), lab.format("Base Sensor"), "enum"),
    )


FEATURES: tuple[Feature, ...] = (
    # ---- sensor and readout -----------------------------------------------------------
    F("SENSOR MODE", "sensor_mode", "Sensor Mode", "enum", desc="AREA, PROGRESSIVE (light sheet), ...", stream="normal"),
    F("READOUT SPEED", "readout_speed", "Readout Speed", "int", desc="1 = slow (low noise), 2 = fast.", stream="normal"),
    F("READOUT DIRECTION", "readout_direction", "Readout Direction", "enum"),
    F("COLORTYPE", "color_type", "Color Type", "enum", writable=False),
    F("BIT PER CHANNEL", "bit_per_channel", "Bits Per Channel", "int", desc="Follows pixel_format."),
    F("DEFECT CORRECT MODE", "defect_correct_mode", "Defect Correction", "enum"),
    F("HOT PIXEL CORRECT LEVEL", "hot_pixel_correct_level", "Hot Pixel Correction", "enum"),
    F("INTENSITY LUT MODE", "intensity_lut_mode", "Intensity LUT Mode", "enum"),
    F("INTENSITY LUT PAGE", "intensity_lut_page", "Intensity LUT Page", "int", writable=False),
    F("EXTRACTION MODE", "extraction_mode", "Extraction Mode", "enum", writable=False),
    F("SENSOR COOLER STATUS", "sensor_cooler_status", "Cooler Status", "enum", writable=False),
    # ---- trigger in ---------------------------------------------------------------------
    F("TRIGGER MODE", "dcam_trigger_mode", "DCAM Trigger Mode", "enum", desc="NORMAL or START (one trigger starts free-run)."),
    F("TRIGGER ACTIVE", "trigger_active", "Trigger Active", "enum", desc="EDGE, LEVEL or SYNCREADOUT."),
    F("TRIGGER GLOBAL EXPOSURE", "trigger_global_exposure", "Trigger Global Exposure", "enum"),
    F("TRIGGER CONNECTOR", "trigger_connector", "Trigger Connector", "enum", writable=False),
    F("TRIGGER TIMES", "trigger_times", "Trigger Times", "int", desc="Frames per trigger."),
    F("TRIGGER DELAY", "trigger_delay_ms", "Trigger Delay", "float", "ms", MS),
    F("INTERNAL TRIGGER HANDLING", "internal_trigger_handling", "Internal Trigger Handling", "enum"),
    # ---- timing (read-only: derived by the camera) --------------------------------------
    F("TIMING READOUT TIME", "timing_readout_time_ms", "Readout Time", "float", "ms", MS, writable=False),
    F("TIMING CYCLIC TRIGGER PERIOD", "timing_cyclic_trigger_period_ms", "Cyclic Trigger Period", "float", "ms", MS, writable=False),
    F("TIMING MIN TRIGGER BLANKING", "timing_min_trigger_blanking_ms", "Min Trigger Blanking", "float", "ms", MS, writable=False),
    F("TIMING MIN TRIGGER INTERVAL", "timing_min_trigger_interval_ms", "Min Trigger Interval", "float", "ms", MS, writable=False),
    F("TIMING GLOBAL EXPOSURE DELAY", "timing_global_exposure_delay_ms", "Global Exposure Delay", "float", "ms", MS, writable=False),
    F("TIMING EXPOSURE", "timing_exposure", "Timing Exposure", "enum", writable=False),
    F("TIMING INVALID EXPOSURE PERIOD", "timing_invalid_exposure_period_ms", "Invalid Exposure Period", "float", "ms", MS, writable=False),
    F("INTERNAL FRAME INTERVAL", "internal_frame_interval_ms", "Frame Interval", "float", "ms", MS, desc="Writable in PROGRESSIVE and DUAL LIGHT SHEET."),
    F("INTERNAL LINE SPEED", "internal_line_speed_m_s", "Line Speed", "float", "m/s", desc="Writable in PROGRESSIVE and DUAL LIGHT SHEET."),
    F("INTERNAL LINE INTERVAL", "line_interval_us", "Line Interval", "float", "µs", US, desc="Writable in PROGRESSIVE and DUAL LIGHT SHEET."),
    # ---- frame bundle, image and buffer layout (read-only) ------------------------------
    F("FRAMEBUNDLE MODE", "framebundle_mode", "Frame Bundle Mode", "enum", writable=False),
    F("FRAMEBUNDLE NUMBER", "framebundle_number", "Frame Bundle Number", "int", writable=False),
    F("FRAMEBUNDLE ROWBYTES", "framebundle_rowbytes", "Frame Bundle Row Bytes", "int", writable=False),
    F("FRAMEBUNDLE FRAME STEP BYTES", "framebundle_frame_step_bytes", "Frame Bundle Step Bytes", "int", writable=False),
    F("IMAGE WIDTH", "image_width_px", "Image Width", "int", "px", writable=False),
    F("IMAGE HEIGHT", "image_height_px", "Image Height", "int", "px", writable=False),
    F("IMAGE ROWBYTES", "image_rowbytes", "Image Row Bytes", "int", writable=False),
    F("IMAGE FRAMEBYTES", "image_framebytes", "Image Frame Bytes", "int", writable=False),
    F("IMAGE TOP OFFSET BYTES", "image_top_offset_bytes", "Image Top Offset", "int", writable=False),
    F("IMAGE CAMERA STAMP", "image_camera_stamp", "Camera Stamp", "int", desc="Value the camera writes into each frame."),
    F("BUFFER ROWBYTES", "buffer_rowbytes", "Buffer Row Bytes", "int", writable=False),
    F("BUFFER FRAMEBYTES", "buffer_framebytes", "Buffer Frame Bytes", "int", writable=False),
    F("BUFFER TOP OFFSET BYTES", "buffer_top_offset_bytes", "Buffer Top Offset", "int", writable=False),
    F("BUFFER PIXEL TYPE", "buffer_pixel_type", "Buffer Pixel Type", "enum", writable=False),
    F("RECORD FIXED BYTES PER FILE", "record_fixed_bytes_per_file", "Record Bytes Per File", "int", writable=False),
    F("RECORD FIXED BYTES PER SESSION", "record_fixed_bytes_per_session", "Record Bytes Per Session", "int", writable=False),
    F("RECORD FIXED BYTES PER FRAME", "record_fixed_bytes_per_frame", "Record Bytes Per Frame", "int", writable=False),
    F("NUMBER OF VIEW", "number_of_view", "Number Of Views", "int", writable=False),
    # ---- trigger out --------------------------------------------------------------------
    F("NUMBER OF OUTPUT TRIGGER CONNECTOR", "number_of_output_trigger_connector", "Output Trigger Connectors", "int", writable=False),
    *_output_trigger(0),
    *_output_trigger(1),
    *_output_trigger(2),
    F("OUTPUT TRIGGER PRE HSYNC COUNT", "output_trigger_pre_hsync_count", "Output Trigger Pre-HSYNC Count", "int"),
    # ---- master pulse -------------------------------------------------------------------
    F("MASTER PULSE MODE", "master_pulse_mode", "Master Pulse Mode", "enum"),
    F("MASTER PULSE TRIGGER SOURCE", "master_pulse_trigger_source", "Master Pulse Trigger Source", "enum"),
    F("MASTER PULSE INTERVAL", "master_pulse_interval_ms", "Master Pulse Interval", "float", "ms", MS),
    F("MASTER PULSE BURST TIMES", "master_pulse_burst_times", "Master Pulse Burst Times", "int"),
    # ---- system and calibration (read-only) ---------------------------------------------
    F("SYSTEM ALIVE", "system_alive", "System Alive", "enum", writable=False),
    F("CONVERSION FACTOR COEFF", "conversion_factor_coeff", "Conversion Factor", "float", "e-/count", writable=False),
    F("CONVERSION FACTOR OFFSET", "conversion_factor_offset", "Conversion Offset", "float", "counts", writable=False),
    F("TIME STAMP PRODUCER", "time_stamp_producer", "Time Stamp Producer", "enum", writable=False),
    F("FRAME STAMP PRODUCER", "frame_stamp_producer", "Frame Stamp Producer", "enum", writable=False),
)

# Properties mapped onto the Voxel AreaCamera API in hamamatsu.py (not generated here).
BASE_MAPPED = frozenset(
    {
        "EXPOSURE TIME",
        "INTERNAL FRAME RATE",
        "BINNING",
        "SUBARRAY HPOS",
        "SUBARRAY HSIZE",
        "SUBARRAY VPOS",
        "SUBARRAY VSIZE",
        "SUBARRAY MODE",
        "IMAGE PIXEL TYPE",
        "TRIGGER SOURCE",
        "TRIGGER POLARITY",
        "SENSOR TEMPERATURE",
        "IMAGE DETECTOR PIXEL WIDTH",
        "IMAGE DETECTOR PIXEL HEIGHT",
        "IMAGE DETECTOR PIXEL NUM HORZ",
        "IMAGE DETECTOR PIXEL NUM VERT",
    }
)


# --------------------------------------------------------------------------------------
# property factory
# --------------------------------------------------------------------------------------
def _limit(key: str, f: Feature) -> Callable[[Any], Any]:
    def get(cam: HamamatsuCamera) -> Any:
        v = cam._dev.fetch_remote(f"{f.node}.{key}", float) * f.scale
        if key == "Inc" and not v:
            return None  # rigup refuses a step of 0; DCAM step 0 means "no step"
        return v

    return get


def _named(fn: Callable, attr: str, ret: type) -> Callable:
    fn.__name__ = attr
    fn.__qualname__ = f"DcamFeatures.{attr}"
    fn.__annotations__ = {"return": ret}
    return fn


def make_property(f: Feature) -> property:
    """Build a rigup-compatible property for one DCAM property."""
    ret: type = {"enum": str, "int": int, "float": float}[f.kind]
    doc = f.desc or f"DCAM {f.node}."

    def fget(cam: HamamatsuCamera) -> Any:
        v = cam._dev.fetch_remote(f.node, ret)
        return v * f.scale if f.kind == "float" else v

    def fset(cam: HamamatsuCamera, value: Any) -> None:
        cam._dev.set_remote(f.node, value / f.scale if f.kind == "float" else value)
        # a mode change can change the frame geometry, pixel format and exposure/frame-rate limits
        cam._refresh_binning_info()
        cam._refresh_exposure_ms()

    fget.__doc__ = doc
    getter = stream(f.stream, label=f.label, desc=doc, units=f.units)(_named(fget, f.attr, ret))
    if not f.writable:
        return property(getter)
    if f.kind == "enum":
        return choice(options=lambda cam, n=f.node: cam._dev.fetch_remote(f"@ee {n}", list))(getter).setter(fset)
    if f.kind == "int":
        return integer(minimum=_limit("Min", f), maximum=_limit("Max", f), step=_limit("Inc", f))(getter).setter(fset)
    return number(minimum=_limit("Min", f), maximum=_limit("Max", f), step=_limit("Inc", f))(getter).setter(fset)


def install_features(cls: type) -> type:
    """Attach every FEATURES property to ``cls`` (class decorator)."""
    for f in FEATURES:
        if f.attr in cls.__dict__:
            raise TypeError(f"{cls.__name__}.{f.attr} already defined; feature table clash")
        prop = make_property(f)
        setattr(cls, f.attr, prop)
        if hasattr(prop, "__set_name__"):
            prop.__set_name__(cls, f.attr)
    return cls


@install_features
class DcamFeatures:
    """Every FEATURES property, as a mixin of ``HamamatsuCamera``. A rigup ``Device`` reads its interface and wraps
    its members for the device thread when its class is defined, so the properties are on a base, not added after."""
