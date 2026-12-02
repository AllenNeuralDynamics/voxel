---
state: draft
---

# Problem codes

`code` identifies the condition. `loc` identifies the affected field, device, or task, and `msg` gives the details for that occurrence. A warning allows the operation to continue. An error can block an edit or acquisition start. A fatal problem prevents the instrument from opening.

## Station and instrument files

`vxl instrument check <name> --json` reports `code`, `loc`, and `msg` under `targets[].violations`. Schema errors carry the file prefix `rig.`, `default.`, or `state.`. For example, `rig.extra_forbidden` identifies an unexpected key in [rig.yaml](config-files/rig.md).

| Code | Meaning |
| --- | --- |
| `station.load` | The station check could not load or validate [station.yaml](config-files/station.md). |
| `station.metadata_schema` | A metadata form's class could not be resolved. The station omits that form from its menu. |
| `target.not_found` | The named instrument folder does not exist. |
| `rig.load`, `default.load`, `state.load` | Reading or parsing the indicated file failed. |
| `rig.missing` | At `["rig"]`, the file is absent, empty, or null. At `["rig", "stage"]`, the file exists but lacks its required [stage mapping](config-files/rig.md#stage). |
| `rig.no_id` | The instrument was constructed without its required ID. Opening through the instrument folder normally assigns one. |
| `rig.target` | The top-level target is missing or does not resolve to a concrete instrument class with configuration and state models. |
| `rig.duplicate_id`, `rig.cross_node_reference` | Components share an ID, or a constructor refers to a device in another process. |
| `rig.remote_node_address` | A remote node has no address. |
| `rig.stage.device_missing` | A stage axis names a device absent from the rig and its nodes. |
| `rig.scan.pacer_missing` | The SPIM scan names an unknown timing device. A step scan also accepts `software`. |
| `rig.autosave.device_missing` | An autosave entry names an unknown device. |
| `rig.reserved_name` | A component uses a reserved name, such as `specimen`, or the reserved prefix `__`. SPIM also reserves `software`. |
| `rig.optics.specimen_missing`, `rig.optics.target_missing` | The optical graph lacks its specimen node or a destination named by a connection. |
| `rig.optics.node_unknown`, `rig.optics.detector_not_device` | An optical node has no matching component, or a detector has no matching device. |
| `rig.wiring.device_missing`, `rig.wiring.receiver_missing` | A wire names an unknown sending device or receiving component. |
| `rig.wiring.pin_shared` | A pin appears on more than one wire. |
| `default.not_default` | A field in `default.yaml` is reserved for saved state, such as the [SPIM acquisition plan](config-files/state.md#plan). |

## Device startup

Rigup builds each device before Voxel checks its interface, pins, and travel limits. An error in either step blocks opening the instrument. A location can point to a rig entry even when the device itself failed to respond.

### Construction

{{#include ../../web/docs/.generated/reference/build-codes.inc}}

### Hardware checks

| Code | Meaning |
| --- | --- |
| `device.autosave.not_writable` | An explicit autosave entry names a missing or read-only property. |
| `rig.camera.geometry` | Reading an area camera's sensor geometry failed. |
| `rig.device.interface`, `rig.device.pins` | The device could not supply its interface or pins. |
| `rig.device.not_camera`, `rig.device.not_laser`, `rig.device.not_linear_axis`, `rig.device.not_discrete_axis` | The device's reported kind cannot serve its configured role. |
| `rig.stage.limit_unavailable` | A stage axis did not return its travel limits. |
| `rig.stage.specimen_outside_limits` | The configured specimen range extends beyond the travel limits reported by the axis. |
| `rig.wiring.unknown_pin`, `rig.wiring.pin_direction`, `rig.wiring.pin_kind` | A connection names an absent pin, uses it in the wrong direction, or is incompatible with its signal kind. |
| `spim.camera.not_area` | A SPIM profile uses a line camera where an area camera is required. |

## Profiles and live state

An edit that introduces a new state error is rejected before the change is saved. A live alert carries a `since` timestamp and clears when its condition clears.

| Code | Meaning |
| --- | --- |
| `device.inconsistent_with_profile` | **Warning.** A reported device property or position differs from the active profile. The alert clears when the values agree. |
| `position.no_such_slot`, `position.wrong_kind` | A saved position names an unknown slot or uses a position the device cannot accept. |
| `positions.unexpected`, `profile.position.unexpected` | An instrument or profile position names an ineligible component. Positions require optical elements backed by devices, on the profile’s light paths for profile positions. |
| `positions.follows_scan_axis` | A SPIM position rule follows the axis that moves during a capture. |
| `profile.position.missing`, `profile.position.not_in_all_profiles` | A required router position is unspecified, or a device positioned in one profile has no setting in another profile that uses it. |
| `profile.position.two_levels` | Both the instrument and the profile set the same device's position. |
| `profile.channel.camera_repeated` | Two channels in one profile use the same camera. |
| `profile.channel.not_detector`, `profile.channel.not_source` | The camera or light named by a channel lacks the corresponding role in the optical graph. |
| `profile.channel.magnification` | A detection path lacks a magnification or the paths to one camera give different magnifications. |
| `profile.channel.no_path` | The optical graph has no route from the light source to the specimen or from the specimen to the camera. |
| `profile.channel.dark` | A route exists, but the profile's selected positions block the illumination or detection path. |
| `profile.fov.not_channel` | A SPIM readout region names a camera outside the profile's channels. |
| `profile.not_found` | A profile update names an unknown profile. |
| `profile.power.unexpected`, `profile.power.wired` | A power setting names a device outside the profile's optical paths or a device whose power is controlled by an analog wire. |
| `profile.power.not_a_choice`, `profile.power.no_such_position` | A power setting names an invalid router or an unknown router position. |
| `profile.power.not_dimmable`, `profile.power.unit`, `profile.power.out_of_range` | The device cannot set power, takes another unit, or reports a range that excludes the requested value. |
| `profile.props_inactive`, `profile.setup_inactive` | A property or setup command targets a component that is not a device on the profile's light paths. |
| `profile.props.no_such_property`, `profile.props.read_only` | The device lacks a saved property or reports it as read-only. Profile application skips that setting. The error blocks acquisition start. |
| `profile.setup.no_such_command` | A saved setup command is absent from the device's reported interface. |
| `profile.spacing.rounded` | **Warning.** The SPIM scan axis rounds the requested frame spacing to its resolution. |
| `profile.tuning_knob.no_timeline`, `profile.tuning_knob.no_signal`, `profile.tuning_knob.no_field` | **Warning.** A tuning knob refers to a missing generator timeline, signal, or signal field. |
| `profile.tuning_knob.duplicate` | **Warning.** Two knobs target the same field of the same signal. |
| `profile.trigger_not_played`, `profile.unstarted` | A SPIM profile omits a required trigger signal, or the trigger chain cannot reach a waiting device. |
| `state.missing`, `state.not_a_dict` | A state edit refers to a missing path or attempts a mapping edit on another kind of value. |

## Timeline validation

The timing view reports checks on the signal definitions and on one sampled cycle. An invalid cycle cannot be loaded into the generator.

| Code | Meaning |
| --- | --- |
| `profile.timeline.no_wires` | The profile assigns a timeline to a generator with no configured output wires. |
| `timeline.samples_not_whole` | The duration and sample rate yield a nonintegral sample count. |
| `timeline.signal.unexpected`, `timeline.signal.kind_mismatch`, `timeline.signal.unit_mismatch` | The signal names an unknown wire, uses an incompatible signal kind, or specifies an incompatible unit. |
| `timeline.signal.edge_loop`, `timeline.signal.edge_unknown_signal` | An edge depends on a cycle of references or names an unknown signal. |
| `timeline.signal.window_outside_timeline`, `timeline.signal.window_reversed` | A signal window extends outside the cycle or ends before it starts. |
| `timeline.signal.on_time`, `timeline.signal.off_time`, `timeline.signal.repeat_time` | The sampled pulse width, off interval, or cycle period is shorter than the receiver's minimum. |
| `timeline.signal.limit`, `timeline.signal.outside_table` | A sampled value exceeds a wire limit or falls outside a correction or calibration table. |
| `timeline.signal.swing_short`, `timeline.signal.turn_overlap` | The device cannot complete the requested swing in time, or two turns are too close together. |

## Acquisition planning and start

SPIM reports task and plan errors as live alerts. Start rechecks live errors and evaluates the requested run against current stage limits, writer memory, and storage.

| Code | Meaning |
| --- | --- |
| `task.profile_missing` | A planned task names an unknown profile. |
| `task.overlap.missing`, `task.overlap.unexpected` | Overlap settings omit a tiled axis or include an axis that is not tiled. |
| `task.path.scan.missing`, `task.path.scan.unexpected` | The scan path omits the scan axis or assigns a direction to another axis. |
| `task.path.grid_start`, `task.path.grid_axes` | The grid start names a non-tiled axis, or the grid order does not list each tiled axis exactly once. |
| `task.path.slowest_alternate` | The slowest grid axis has an alternating direction even though it never repeats. |
| `task.path.as_given_needs_points`, `task.region.explicit_points_untiled` | “As given” requires explicit points. Explicit points must name the tiled axes. |
| `task.region.outside_specimen` | A task extends beyond the configured specimen range. An instrument with that saved task can open and accept unrelated edits. Start is blocked. |
| `task.metadata.required` | A planned task has an empty required metadata field. Its location identifies the task and field. |
| `task.plan.resolution_missing`, `task.plan.sensor_missing` | The planner lacks a stage resolution or a sensor description needed by the task. |
| `task.plan.failed`, `task.plan.no_stops` | Planning raised an exception, or no tile intersects the task region. |
| `task.plan.outside_limits` | Planned travel exceeds the stage's reported limits. The start check includes the run-up required for a sweep. |
| `task.folder.empty`, `task.folder.long` | A task leaves a folder level empty, or a generated path component exceeds the byte limit. |

### Start checks

{{#include ../../web/docs/.generated/reference/acquisition-start-codes.inc}}

## Recorded acquisition failures

These codes persist in [run history](../usage/run-history-and-data.md) after a visit or acquisition ends.

| Code | Meaning |
| --- | --- |
| `acquisition.frames_missing` | A visit ended with planned frames unaccounted for. Frames recorded as dropped are already accounted for. |
| `acquisition.visit_failed`, `acquisition.failed` | An exception ended the visit or acquisition. A capture error retains its original failure code. |
| `acquisition.interrupted` | Recovery found an acquisition with no recorded end after the station stopped. |
