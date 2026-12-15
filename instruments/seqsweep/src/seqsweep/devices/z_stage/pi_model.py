"""Config of the PI Z stage: how to reach the controller and how to reference it."""

from pydantic import Field
from vxlib.schema import FrozenModel


class PiZStageConfig(FrozenModel):
    """Connection settings of the PI Z stage.

    The connection settings come from the config; no defaults. The limits, park position and timeouts are not here:
    they are the ``ZStage`` settings, shared with the simulated stage.
    """

    serial: str = Field(min_length=1, description="USB serial number of the controller")
    axis: str = Field(min_length=1, description="Controller axis name of the Z stage")
    controller: str = Field(min_length=1, description="PI controller model, as pipython names it (e.g. C-414)")
    reference_velocity_mm_s: float = Field(
        gt=0,
        allow_inf_nan=False,
        description="Speed of the reference move, set before it starts. Required: a reference speed of 0 on the "
        "controller makes reference moves impossible",
    )
    on_target_tolerance_mm: float = Field(
        gt=0,
        allow_inf_nan=False,
        description="Half-width of the on-target band around a target, checked by the driver (not written to the "
        "controller). A move is reported as ended only once the stage is inside the band; if it is too small, a move "
        "can look as if it never ends",
    )
