"""The codes of the issues that SeqSweep reports about its ``rig`` before any device opens."""

from vxlib.issues import IssueCode


class ConfigIssueCode(IssueCode):
    """Checks of the ``rig`` section of the SeqSweep config: each role must name a device that the rig has."""

    SCAN_CONTROLLER_MISSING = (
        "rig.scan_controller.device_missing",
        "`scan_controller` names a device that the rig does not have.",
    )
    Z_STAGE_MISSING = (
        "rig.z_stage.device_missing",
        "`z_stage` names a device that the rig does not have.",
    )
