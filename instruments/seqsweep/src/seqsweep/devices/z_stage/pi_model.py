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
