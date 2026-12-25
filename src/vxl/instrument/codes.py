"""The codes of the issues that an instrument reports, whatever its kind."""

from vxlib.issues import IssueCode


class FileIssueCode(IssueCode):
    """Checks of an instrument's files, made before any device opens. A problem in `rig.yaml` or `default.yaml`
    is fatal, and so is a `state.json` that does not parse or validate."""

    RIG_LOAD = "rig.load", "`rig.yaml` could not be read or parsed."
    DEFAULT_LOAD = "default.load", "`default.yaml` could not be read or parsed."
    STATE_LOAD = "state.load", "`state.json` could not be read or parsed."
    RIG_MISSING = "rig.missing", "The instrument folder has no `rig.yaml`, or the file is empty."
    RIG_NO_ID = "rig.no_id", "The instrument was built without its ID. Opening it through its folder writes one."
    RIG_TARGET = (
        "rig.target",
        "The top-level `target` is missing, or it does not name an instrument class with config and state models.",
    )
    RIG_STAGE_DEVICE_MISSING = "rig.stage.device_missing", "A stage axis names a device that the rig does not have."
    RIG_AUTOSAVE_DEVICE_MISSING = (
        "rig.autosave.device_missing",
        "An `autosave` entry names a device that the rig does not have.",
    )
    RIG_RESERVED_NAME = (
        "rig.reserved_name",
        (
            "A component uses a name that Voxel keeps for itself, such as `specimen`, or a name that starts with "
            "`__`. SPIM also keeps `software`."
        ),
    )
    RIG_OPTICS_SPECIMEN_MISSING = "rig.optics.specimen_missing", "The optics graph has no `specimen` node."
    RIG_OPTICS_TARGET_MISSING = (
        "rig.optics.target_missing",
        "An optics connection leads to a node that the graph does not have.",
    )
    RIG_OPTICS_NODE_UNKNOWN = (
        "rig.optics.node_unknown",
        "The optics graph names a node that is neither a device nor a part.",
    )
    RIG_OPTICS_DETECTOR_NOT_DEVICE = "rig.optics.detector_not_device", "A detector of the optics graph is not a device."
    RIG_WIRING_DEVICE_MISSING = "rig.wiring.device_missing", "A wire is sent by a device that the rig does not have."
    RIG_WIRING_RECEIVER_MISSING = (
        "rig.wiring.receiver_missing",
        "A wire is received by a component that the rig does not have.",
    )
    RIG_WIRING_PIN_SHARED = "rig.wiring.pin_shared", "A pin is on more than one wire."
    DEFAULT_NOT_DEFAULT = (
        "default.not_default",
        "`default.yaml` sets a field that only saved state may hold, such as a SPIM plan.",
    )


class DeviceIssueCode(IssueCode):
    """Checks of the devices once they are built: their kinds, pins, cameras and stage limits. An error
    blocks opening the instrument."""

    RIG_DEVICE_INTERFACE = "rig.device.interface", "The device did not report its interface."
    RIG_DEVICE_PINS = "rig.device.pins", "The device did not report its pins."
    RIG_DEVICE_NOT_CAMERA = "rig.device.not_camera", "The rig uses the device as a camera, but it reports another kind."
    RIG_DEVICE_NOT_LASER = "rig.device.not_laser", "The rig uses the device as a laser, but it reports another kind."
    RIG_DEVICE_NOT_LINEAR_AXIS = (
        "rig.device.not_linear_axis",
        "The rig uses the device as a stage axis, but it is not a linear axis.",
    )
    RIG_DEVICE_NOT_DISCRETE_AXIS = (
        "rig.device.not_discrete_axis",
        "The rig uses the device as a router of the optics, but it is not a discrete axis.",
    )
    RIG_CAMERA_GEOMETRY = "rig.camera.geometry", "An area camera did not report its sensor geometry."
    RIG_STAGE_LIMIT_UNAVAILABLE = "rig.stage.limit_unavailable", "A stage axis did not report its travel limits."
    RIG_STAGE_SPECIMEN_OUTSIDE_LIMITS = (
        "rig.stage.specimen_outside_limits",
        "The configured specimen range reaches past the travel limits that the axis reports.",
    )
    RIG_WIRING_UNKNOWN_PIN = "rig.wiring.unknown_pin", "A wire names a pin that the device does not have."
    RIG_WIRING_PIN_DIRECTION = (
        "rig.wiring.pin_direction",
        "A wire uses a pin in a direction that the pin does not support.",
    )
    RIG_WIRING_PIN_KIND = (
        "rig.wiring.pin_kind",
        "A wire joins a pin whose kind does not fit the wire, such as an analog wire on a digital pin.",
    )
    DEVICE_AUTOSAVE_NOT_WRITABLE = (
        "device.autosave.not_writable",
        "An `autosave` entry names a property that the device does not have, or that it cannot write.",
    )


class ProfileIssueCode(IssueCode):
    """Checks of profiles, positions and state edits, against the rig and the live devices. An edit that adds
    an error is refused."""

    PROFILE_NOT_FOUND = "profile.not_found", "An edit names a profile that does not exist."
    PROFILE_CHANNEL_CAMERA_REPEATED = (
        "profile.channel.camera_repeated",
        "Two channels of one profile use the same camera.",
    )
    PROFILE_CHANNEL_NOT_DETECTOR = (
        "profile.channel.not_detector",
        "A channel's camera is not a detector of the optics graph.",
    )
    PROFILE_CHANNEL_NOT_SOURCE = "profile.channel.not_source", "A channel's light is not a source of the optics graph."
    PROFILE_CHANNEL_MAGNIFICATION = (
        "profile.channel.magnification",
        "A detection path has no magnification, or the paths to one camera give different magnifications.",
    )
    PROFILE_CHANNEL_NO_PATH = (
        "profile.channel.no_path",
        "The optics graph has no route from the light to the specimen, or from the specimen to the camera.",
    )
    PROFILE_CHANNEL_DARK = (
        "profile.channel.dark",
        "A route exists, but the profile's positions block the light on its way to the specimen or to the camera.",
    )
    POSITIONS_UNEXPECTED = (
        "positions.unexpected",
        "An instrument position names a component that is not a device of the optics.",
    )
    PROFILE_POSITION_UNEXPECTED = (
        "profile.position.unexpected",
        "A profile position names a component that is not a device on the profile's light paths.",
    )
    PROFILE_POSITION_MISSING = (
        "profile.position.missing",
        "A router on the profile's light paths has no position, in the profile or in the instrument's positions.",
    )
    PROFILE_POSITION_NOT_IN_ALL_PROFILES = (
        "profile.position.not_in_all_profiles",
        ("Another profile sets a device that is on this profile's light paths too, but this profile does not set it."),
    )
    PROFILE_POSITION_TWO_LEVELS = (
        "profile.position.two_levels",
        "Both the instrument's positions and the profile set the same device.",
    )
    POSITION_NO_SUCH_SLOT = "position.no_such_slot", "A saved position names a slot that the device does not have."
    POSITION_WRONG_KIND = "position.wrong_kind", "A saved position is of a kind that the device does not take."
    PROFILE_POWER_UNEXPECTED = (
        "profile.power.unexpected",
        "A power setting names a device that is not on the profile's light paths.",
    )
    PROFILE_POWER_WIRED = "profile.power.wired", "A power setting names a device whose power an analog wire sets."
    PROFILE_POWER_NOT_A_CHOICE = (
        "profile.power.not_a_choice",
        "A power setting names a router that does not choose between powers.",
    )
    PROFILE_POWER_NO_SUCH_POSITION = (
        "profile.power.no_such_position",
        "A power setting names a position that the router does not have.",
    )
    PROFILE_POWER_NOT_DIMMABLE = (
        "profile.power.not_dimmable",
        "A power setting names a device that cannot set its power.",
    )
    PROFILE_POWER_UNIT = "profile.power.unit", "A power is given in a unit that the device does not take."
    PROFILE_POWER_OUT_OF_RANGE = "profile.power.out_of_range", "A power is outside the range that the device reports."
    PROFILE_PROPS_INACTIVE = (
        "profile.props_inactive",
        "Saved properties name a component that is not a device on the profile's light paths.",
    )
    PROFILE_SETUP_INACTIVE = (
        "profile.setup_inactive",
        "A setup command names a component that is not a device on the profile's light paths.",
    )
    PROFILE_PROPS_NO_SUCH_PROPERTY = (
        "profile.props.no_such_property",
        (
            "A saved property is not one of the device's properties. Applying the profile skips it, and Start is "
            "refused."
        ),
    )
    PROFILE_PROPS_READ_ONLY = (
        "profile.props.read_only",
        ("A saved property is one that the device cannot write. Applying the profile skips it, and Start is refused."),
    )
    PROFILE_SETUP_NO_SUCH_COMMAND = (
        "profile.setup.no_such_command",
        "A setup command is not one of the device's commands.",
    )
    PROFILE_TUNING_KNOB_NO_TIMELINE = (
        "profile.tuning_knob.no_timeline",
        "A warning: a tuning knob names a generator that has no timeline in the profile.",
    )
    PROFILE_TUNING_KNOB_NO_SIGNAL = (
        "profile.tuning_knob.no_signal",
        "A warning: a tuning knob names a wire that has no signal in the generator's timeline.",
    )
    PROFILE_TUNING_KNOB_NO_FIELD = (
        "profile.tuning_knob.no_field",
        "A warning: a tuning knob names a field that the signal does not have.",
    )
    PROFILE_TUNING_KNOB_DUPLICATE = (
        "profile.tuning_knob.duplicate",
        "A warning: two knobs turn the same field of the same signal.",
    )
    DEVICE_INCONSISTENT_WITH_PROFILE = (
        "device.inconsistent_with_profile",
        (
            "A warning: a device reports a property or position that differs from the active profile. It clears when "
            "they agree again."
        ),
    )
    STATE_MISSING = "state.missing", "A state edit names a path that does not exist."
    STATE_NOT_A_DICT = "state.not_a_dict", "A state edit treats a value as a mapping, but the value is not one."


class TimelineIssueCode(IssueCode):
    """Checks of a profile's timelines against the wiring, and of the signals they sample. A cycle with an
    error is not sent to its generator."""

    PROFILE_TIMELINE_NO_WIRES = (
        "profile.timeline.no_wires",
        "The profile gives a timeline to a generator that has no wires.",
    )
    TIMELINE_SAMPLES_NOT_WHOLE = (
        "timeline.samples_not_whole",
        "The duration and sample rate do not give a whole number of samples.",
    )
    TIMELINE_SIGNAL_UNEXPECTED = "timeline.signal.unexpected", "A signal names a wire that the generator does not have."
    TIMELINE_SIGNAL_KIND_MISMATCH = (
        "timeline.signal.kind_mismatch",
        "A signal is of a kind that its wire does not take.",
    )
    TIMELINE_SIGNAL_UNIT_MISMATCH = "timeline.signal.unit_mismatch", "A signal uses a unit that its wire does not take."
    TIMELINE_SIGNAL_EDGE_LOOP = (
        "timeline.signal.edge_loop",
        "A signal's edge depends on itself through a cycle of references.",
    )
    TIMELINE_SIGNAL_EDGE_UNKNOWN_SIGNAL = (
        "timeline.signal.edge_unknown_signal",
        "A signal's edge names a signal that the timeline does not have.",
    )
    TIMELINE_SIGNAL_WINDOW_OUTSIDE_TIMELINE = (
        "timeline.signal.window_outside_timeline",
        "A signal's window reaches outside the cycle.",
    )
    TIMELINE_SIGNAL_WINDOW_REVERSED = "timeline.signal.window_reversed", "A signal's window ends before it starts."
    TIMELINE_SIGNAL_ON_TIME = "timeline.signal.on_time", "The sampled pulse is shorter than the receiver needs."
    TIMELINE_SIGNAL_OFF_TIME = (
        "timeline.signal.off_time",
        "The sampled time between pulses is shorter than the receiver needs.",
    )
    TIMELINE_SIGNAL_REPEAT_TIME = "timeline.signal.repeat_time", "The sampled cycle is shorter than the receiver needs."
    TIMELINE_SIGNAL_LIMIT = "timeline.signal.limit", "A sampled value is past a limit of the wire."
    TIMELINE_SIGNAL_OUTSIDE_TABLE = (
        "timeline.signal.outside_table",
        "A sampled value is outside a correction or calibration table.",
    )
    TIMELINE_SIGNAL_SWING_SHORT = "timeline.signal.swing_short", "The device cannot finish the requested swing in time."
    TIMELINE_SIGNAL_TURN_OVERLAP = "timeline.signal.turn_overlap", "Two turns of the signal are too close together."


class TaskIssueCode(IssueCode):
    """Checks of the tasks in the plan, the same for every instrument kind."""

    TASK_PROFILE_MISSING = "task.profile_missing", "A task names a profile that does not exist."
    TASK_METADATA_INVALID = (
        "task.metadata.invalid",
        (
            "A metadata field of a task is empty but required, or does not fit the metadata type. Its place names the "
            "task and the field."
        ),
    )
    TASK_FOLDER_EMPTY = "task.folder.empty", "A level of a task's folder name comes out empty."
    TASK_FOLDER_LONG = "task.folder.long", "A level of a task's folder name is longer than file systems allow."


class StorageIssueCode(IssueCode):
    """Checks of the storage that the next run writes to, the same for every instrument kind. The instrument checks it
    again in the background each time the storage, the stores or the plan's cameras change."""

    STORAGE_UNKNOWN = (
        "storage.unknown",
        "The storage names a store without its address, which a window gives when it chooses the store.",
    )
    STORAGE_NOT_WRITABLE = (
        "storage.not_writable",
        "A camera of the plan cannot write to the storage from its computer. Its place names the camera.",
    )


__all__ = [
    "DeviceIssueCode",
    "FileIssueCode",
    "ProfileIssueCode",
    "StorageIssueCode",
    "TaskIssueCode",
    "TimelineIssueCode",
]
