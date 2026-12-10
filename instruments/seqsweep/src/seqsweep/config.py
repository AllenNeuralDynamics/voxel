"""The ``rig`` section of the SeqSweep config: the installation, as opposed to the run settings in ``default``."""

from typing import Self

from pydantic import Field, model_validator
from rigup.config import RigConfig
from vxlib.issues import Problem, Problems

from vxl.devices.base import DeviceId

from .codes import ConfigIssueCode


class SeqSweepConfig(RigConfig, frozen=True):
    """The installation: a rig (``devices`` and ``nodes``, inherited) plus the role each device plays. It is loaded
    once and never edited at runtime. It follows Voxel's ``InstrumentConfig``: the same ``problems()`` check, with
    codes and file locations, and the same section names to add (``stage``, ``optics``, ``wiring``) as the cameras,
    lasers and Z stage become devices.
    """

    scan_controller: DeviceId = Field(description="ID of the scan controller in the rig")
    # TODO: cameras, lasers, z_stage roles

    def problems(self) -> Problems:
        """Check that each role names a device of the rig. What a device reports about itself is checked at open."""
        return Problems(
            Problem.not_configured(
                "Device", device, code=ConfigIssueCode.SCAN_CONTROLLER_MISSING, loc=("scan_controller",)
            )
            for device in (self.scan_controller,)
            if device not in self.all_devices
        )

    @model_validator(mode="after")
    def _check_roles(self) -> Self:
        self.problems().raise_if_any(type(self).__name__)
        return self
