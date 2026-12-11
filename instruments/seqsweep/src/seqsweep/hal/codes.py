"""The codes of the issues that the SeqSweep HAL reports when it opens."""

from vxlib.issues import IssueCode


class HalIssueCode(IssueCode):
    """Checks of the devices of a SeqSweep rig once they are built: each role needs the right kind of device."""

    DEVICE_INTERFACE = "hal.device.interface", "A built device did not report its interface."
    NOT_SCAN_CONTROLLER = (
        "hal.scan_controller.not_scan_controller",
        "The rig uses the device as the scan controller, but it reports another kind.",
    )
    NOT_Z_STAGE = (
        "hal.z_stage.not_z_stage",
        "The rig uses the device as the Z stage, but it reports another kind.",
    )
