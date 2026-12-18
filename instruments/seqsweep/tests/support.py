"""Shared builders for the SeqSweep tests: a simulated rig with an ACS scan controller and a Z stage."""

from seqsweep.config import SeqSweepConfig
from seqsweep.seqsweep_config_model import OpticsConfig, SeqSweepInstrumentConfig, SeqSweepInstrumentDefaults

ACS_TARGET = "seqsweep.devices.scan_controller.simulated.SimulatedScanController"
ACS_INIT = {"move_velocity_mm_s": 50, "motion_timeout_s": 60}
Z_TARGET = "seqsweep.devices.z_stage.simulated.SimulatedZStage"
Z_INIT = {
    "limits_um": [3000, 7000],
    "park_um": 7000,
    "settle_s": 0,
    "motion_timeout_s": 60,
    "initial_velocity_mm_s": 1.0,
}
DEFAULTS = SeqSweepInstrumentDefaults(
    scan_axis="x",
    optics=OpticsConfig(tdi_pixel_um=5.0, magnification=20.0, tdi_image_width_px=4352),
    chamber_edge_margin_mm=10,
    scan_safe_range_mm=(125.0, 178.75),
    max_line_rate_hz=470000,
    chambers_step_mm={1: 200.25, 2: 155.0, 3: 109.75},
)


def make_rig(
    scan_controller: str = "acs",
    z_stage: str = "z",
    acs_init: dict | None = None,
    z_init: dict | None = None,
    abort_timeout_s: float | None = None,
    startup_timeout_s: float | None = None,
) -> SeqSweepConfig:
    """The rig; the timeouts are left to their defaults unless given."""
    extra = {} if abort_timeout_s is None else {"abort_timeout_s": abort_timeout_s}
    if startup_timeout_s is not None:
        extra["startup_timeout_s"] = startup_timeout_s
    return SeqSweepConfig(
        devices={
            "acs": {"target": ACS_TARGET, "init": {**ACS_INIT, **(acs_init or {})}},
            "z": {"target": Z_TARGET, "init": {**Z_INIT, **(z_init or {})}},
        },
        scan_controller=scan_controller,
        z_stage=z_stage,
        **extra,
    )


def make_config(rig: SeqSweepConfig) -> SeqSweepInstrumentConfig:
    return SeqSweepInstrumentConfig(rig=rig, default=DEFAULTS)
