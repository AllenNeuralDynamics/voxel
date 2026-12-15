"""Config of the PI Z stage: how to reach the controller and whether it may reference the axis."""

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
    reference_on_open: bool = Field(
        default=False,
        description="Reference an unreferenced axis when the stage opens; referencing moves the stage to its "
        "reference mark, so by default an unreferenced axis is refused",
    )
    reference_velocity_mm_s: float = Field(
        gt=0,
        allow_inf_nan=False,
        description="Speed of the reference move, set before it starts. Required: a reference speed of 0 on the "
        "controller makes reference moves impossible",
    )
    on_target_window_mm: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="Smallest on-target window; a smaller window on the controller is widened to this, so that a "
        "move is reported as ended. None: the controller's window is left alone",
    )
