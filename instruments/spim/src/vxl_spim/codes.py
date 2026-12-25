"""The codes of the issues that a SPIM instrument reports."""

from vxlib.issues import IssueCode


class SPIMIssueCode(IssueCode):
    """Checks of a SPIM instrument: its scan, cameras, profiles and the tasks it plans and runs. The checks of
    Start run before live view stops."""

    RIG_SCAN_PACER_MISSING = (
        "rig.scan.pacer_missing",
        "The scan's pacer names a device that the rig does not have. A step scan also takes `software`.",
    )
    SPIM_CAMERA_NOT_AREA = "spim.camera.not_area", "A profile uses a line camera where SPIM needs an area camera."
    POSITIONS_FOLLOWS_SCAN_AXIS = (
        "positions.follows_scan_axis",
        "A position rule follows the axis that moves during a capture. Follow a tiled axis instead.",
    )
    PROFILE_FOV_NOT_CHANNEL = (
        "profile.fov.not_channel",
        "A readout region names a camera that none of the profile's channels uses.",
    )
    PROFILE_SPACING_ROUNDED = (
        "profile.spacing.rounded",
        "A warning: the scan axis rounds the requested frame spacing to its resolution.",
    )
    PROFILE_TRIGGER_NOT_PLAYED = (
        "profile.trigger_not_played",
        "The profile's timeline does not play a trigger signal that a capture needs.",
    )
    PROFILE_UNSTARTED = (
        "profile.unstarted",
        "No signal of the profile starts the chain of triggers, so a waiting device never runs.",
    )
    TASK_OVERLAP_MISSING = "task.overlap.missing", "A task's overlap leaves out a tiled axis."
    TASK_OVERLAP_UNEXPECTED = "task.overlap.unexpected", "A task's overlap names an axis that is not tiled."
    TASK_POSITION_UNEXPECTED = (
        "task.position.unexpected",
        "A task can override only a device in the instrument's positions.",
    )
    TASK_PATH_SCAN_MISSING = "task.path.scan.missing", "A task's path does not give the scan axis a direction."
    TASK_PATH_SCAN_UNEXPECTED = (
        "task.path.scan.unexpected",
        "A task's path gives a scan direction to an axis that is not the scan axis.",
    )
    TASK_PATH_GRID_START = "task.path.grid_start", "A grid's start names an axis that is not tiled."
    TASK_PATH_GRID_AXES = "task.path.grid_axes", "A grid does not list each tiled axis exactly once."
    TASK_PATH_SLOWEST_ALTERNATE = (
        "task.path.slowest_alternate",
        "The slowest axis of a grid alternates, but it never repeats.",
    )
    TASK_PATH_AS_GIVEN_NEEDS_POINTS = (
        "task.path.as_given_needs_points",
        "A path that keeps the tiles as given needs explicit points.",
    )
    TASK_REGION_EXPLICIT_POINTS_UNTILED = (
        "task.region.explicit_points_untiled",
        "A region's explicit points do not name the tiled axes.",
    )
    TASK_REGION_OUTSIDE_SPECIMEN = (
        "task.region.outside_specimen",
        (
            "A task reaches past the configured specimen range. The instrument still opens and takes other edits, but"
            " Start is refused."
        ),
    )
    TASK_PLAN_RESOLUTION_MISSING = (
        "task.plan.resolution_missing",
        "A stage axis has not reported its resolution, so the task cannot be planned yet.",
    )
    TASK_PLAN_SENSOR_MISSING = (
        "task.plan.sensor_missing",
        "A camera of the task has not reported its sensor, so the task cannot be planned yet.",
    )
    TASK_PLAN_FAILED = "task.plan.failed", "Planning the task raised an error."
    TASK_PLAN_NO_STOPS = "task.plan.no_stops", "No tile of the task meets its region."
    TASK_PLAN_OUTSIDE_LIMITS = (
        "task.plan.outside_limits",
        "The planned travel is past the stage's reported limits. The check counts the run-up that a sweep needs.",
    )
    ACQUISITION_FOLDER_EXISTS = "acquisition.folder.exists", "The run folder already exists at the chosen destination."
    WRITER_MEMORY = (
        "writer.memory",
        (
            "A camera needs more write-buffer memory than its computer gives it. Start is refused before live view "
            "stops."
        ),
    )
    STORAGE_SPACE = "storage.space", "The estimated output for a disk is more than its free space. Start is refused."


__all__ = ["SPIMIssueCode"]
