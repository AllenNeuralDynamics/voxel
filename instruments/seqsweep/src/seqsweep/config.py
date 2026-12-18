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
    z_stage: DeviceId = Field(description="ID of the Z stage in the rig")
    # TODO: measure on the instrument how long the ACS abort takes; 5 s is a guess
    abort_timeout_s: float = Field(
        default=5.0,
        gt=0,
        allow_inf_nan=False,
        description="Longest to wait for the scan controller and the Z stage to abort; an abort moves nothing",
    )
    startup_timeout_s: float = Field(
        default=120.0,
        gt=0,
        allow_inf_nan=False,
        description=(
            "Longest the whole start may take (retract, home, reference, park), including the device calls "
            "themselves; a start that takes longer fails the open and stops both stages. Keep it above the sum of "
            "the devices' motion_timeout_s for the longest path, so a device's own timeout answers first"
        ),
    )
    # TODO: roles for the cameras and lasers, once each is a device.
    # TODO: stage (x, y, z -> device), as in Voxel's InstrumentConfig. Needs the ACS split into axis devices, or a
    #       HAL that accepts a combined scan controller (ask Walter).
    # TODO: optics (lasers, TDI cameras, EDOF/flip-mount routers) once those are Voxel devices.
    # TODO: wiring for the slide-2 trigger chain, once the devices declare their pins (ACS, Z stage, cameras).
    #       Today scan_pass.acsp drives only the line trigger (RS422 -> TDI cameras) and the laser power gate. The
    #       frame gate (-> frame grabbers, which run free) and the Z-ramp gate (-> C-414, plus its on-target return)
    #       are wired but carry no signal. The line trigger is made inside the ACS, so it runs with nothing connected.
    #       Mark which wires carry a signal, so a startup check does not imply that a gate works when it does not.

    def problems(self) -> Problems:
        """Check that each role names a device of the rig. What a device reports about itself is checked at open."""
        roles = (
            ("scan_controller", self.scan_controller, ConfigIssueCode.SCAN_CONTROLLER_MISSING),
            ("z_stage", self.z_stage, ConfigIssueCode.Z_STAGE_MISSING),
        )
        return Problems(
            Problem.not_configured("Device", device, code=code, loc=(role,))
            for role, device, code in roles
            if device not in self.all_devices
        )

    @model_validator(mode="after")
    def _check_roles(self) -> Self:
        self.problems().raise_if_any(type(self).__name__)
        return self
