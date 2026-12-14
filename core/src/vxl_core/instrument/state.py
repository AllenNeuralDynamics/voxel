"""What the operator edits: the profiles of an instrument and the rest of its saved state, in ``default.yaml`` and
``state.json``."""

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from itertools import pairwise, product
from typing import Annotated, Any, Literal, Self, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from rigup.device import OperationRequest
from vxlib.issues import Level, Problem, Problems
from vxlib.schema import FrozenModel, Key, UniqueList, identifier, repeated
from vxlib.units import Quantity

from vxl_core.devices.base import DeviceId
from vxl_core.devices.camera.base import PixelFormat
from vxl_core.instrument.codes import ProfileIssueCode, TaskIssueCode, TimelineIssueCode
from vxl_core.instrument.config import InstrumentConfig, NotDefault
from vxl_core.instrument.samples import render
from vxl_core.instrument.signals import Timeline, TuningField
from vxl_core.metadata import GENERAL_ID, IMAGING_TYPE_ID, MetadataSchema, imaging_schema
from vxl_core.optics import AxisPosition, SpecimenAxis
from vxl_core.storage import DEFAULT_FOLDER_LAYOUT, FolderLayout, StorageSpec
from vxl_core.wiring import PinRef, Wire, WireName

ProfileId = Annotated[str, identifier("Profile id")]

PropertyName = Annotated[str, Field(min_length=1)]
"""The name of a property that a device class declares, such as ``exposure_time_ms``."""


ChannelName = Annotated[str, identifier("Channel name")]
"""The name of a channel of a profile, such as ``gfp``: what its cameras image."""

type ChannelCameras = Annotated[dict[DeviceId, DeviceId], Field(min_length=1)]
"""The cameras of 1 channel, each with the light it uses."""


type PowerMode = Literal["full", "dim"]
"""Which powers of a profile are in use."""


class Power(FrozenModel):
    """Software-controlled laser or modulator power, expressed in the device's unit.
    A scalar applies at every router position. Use a mapping when different light paths
    need different powers, and name the device selecting the path in ``router``.
    """

    full: dict[str, Quantity] | Quantity
    dim: dict[str, Quantity] | Quantity | None = None
    router: DeviceId | None = None

    @model_validator(mode="after")
    def _positions_need_a_router(self) -> Self:
        if self.router is None and (isinstance(self.full, dict) or isinstance(self.dim, dict)):
            raise ValueError("A power for each position needs a router")
        return self

    def at(self, mode: PowerMode, position: str | None = None) -> Quantity | None:
        """Resolve power at the current router position. A missing dim setting falls
        back to full power for that position. Return ``None`` if neither supplies a value.
        """
        for level in (self.dim, self.full) if mode == "dim" else (self.full,):
            if not isinstance(level, dict):
                if level is not None:
                    return level
            elif position is not None and position in level:
                return level[position]
        return None

    def replace(self, mode: PowerMode, power: Quantity, position: str | None = None) -> Self:
        """Return a copy with the selected power changed. Editing a mapping requires
        a position. If full power is a mapping, the first dim override applies only at
        the selected position. Other positions still fall back to full power.
        """
        level = self.full if mode == "full" or self.dim is None else self.dim
        if not isinstance(level, dict):
            return self.model_copy(update={mode: power})
        if position is None:
            raise ValueError(f"a power for each position of '{self.router}' needs a position")
        kept = level if mode == "full" or self.dim is not None else {}
        return self.model_copy(update={mode: {**kept, position: power}})

    def problems(self, lowest: Quantity, highest: Quantity) -> Problems:
        """The problems of the powers against the lowest and highest power of the device: each is in its unit and
        inside its range."""
        problems = Problems()
        for mode, level in (("full", self.full), ("dim", self.dim)):
            if level is None:
                continue
            for power in level.values() if isinstance(level, dict) else [level]:
                if power.unit != lowest.unit:
                    msg = f"{mode.capitalize()} power is in {power.unit}, but this device takes {lowest.unit}."
                    problems.add(ProfileIssueCode.PROFILE_POWER_UNIT, msg, mode)
                elif not lowest.number <= power.number <= highest.number:
                    can = f"{lowest.number:g} to {highest.number:g} {lowest.unit}"
                    msg = f"{mode.capitalize()} power {power} is outside the range {can}."
                    problems.add(ProfileIssueCode.PROFILE_POWER_OUT_OF_RANGE, msg, mode)
        return problems


class TuningKnob(FrozenModel):
    """Expose one field of a profile's timeline in the live view. The generator and wire
    identify the signal. For a start or end edge, the knob changes its offset from the reference edge.
    """

    label: Annotated[str, Field(min_length=1, pattern=r"\S")]
    generator: DeviceId
    wire: WireName
    field: TuningField


class Profile(FrozenModel):
    """A set of channels imaged together under the same device settings.

    Each channel maps its cameras to their light sources. A camera can belong to only
    one channel per profile. If a played analog signal sets a light's power, adjust
    that signal in its generator's timeline. The ``power`` table is for software-controlled levels.
    """

    channels: dict[ChannelName, ChannelCameras] = Field(min_length=1)
    positions: dict[DeviceId, AxisPosition] = Field(default_factory=dict)
    power: dict[DeviceId, Power] = Field(default_factory=dict)
    props: dict[DeviceId, dict[PropertyName, Any]] = Field(default_factory=dict)
    setup: dict[DeviceId, list[OperationRequest]] = Field(default_factory=dict)
    timelines: dict[DeviceId, Timeline] = Field(default_factory=dict)
    tuning_knobs: list[TuningKnob] = Field(default_factory=list)
    desc: str = ""
    label: str | None = None

    def lights(self) -> dict[DeviceId, DeviceId]:
        """Map each camera to its light source across all channels."""
        return {camera: light for cameras in self.channels.values() for camera, light in cameras.items()}

    def pixel_format(self, camera: DeviceId) -> PixelFormat | None:
        """The pixel format this profile sets on ``camera``, or None when it saves none and the camera keeps the one
        it has."""
        return self.props.get(camera, {}).get("pixel_format")

    def live_inputs(self, config: InstrumentConfig) -> dict[PinRef, Wire]:
        """Find the wire feeding each receiving pin for this profile. Generators
        contribute only wires named in their timelines. Profile cameras and stage axes
        can supply their own pulses, so their outputs count without a timeline.
        """
        played = {generator: set(timeline.signals) for generator, timeline in self.timelines.items()}
        found: dict[PinRef, Wire] = {}
        for sender in (*played, *self.lights(), *config.stage.devices().values()):
            for name, wire in config.wiring.outputs(sender).items():
                if sender not in played or name in played[sender]:
                    found.update(dict.fromkeys(wire.to, Wire(sender, name, wire)))
        return found

    def path_nodes(self, config: InstrumentConfig) -> set[str]:
        """Collect nodes on any illumination or detection path for these channels,
        allowing every router position. This includes routes inactive at the current position.
        """
        nodes: set[str] = set()
        for camera, light in self.lights().items():
            optics = config.optics
            for path in (*optics.paths_from(light, {}), *optics.paths_to(camera, {})):
                nodes.update(path.nodes)
        return nodes

    def problems(self, config: InstrumentConfig) -> Problems:
        """Return the problems of this profile against ``config``."""
        problems = self._channel_problems(config)
        if problems.errors():  # checks below read the light paths, so a wrong channel would repeat as their problems
            problems += self._timeline_problems(config)
            problems += self._tuning_knob_problems()
            return problems
        nodes = self.path_nodes(config)

        positions = self._position_problems(config, nodes)
        problems += positions
        if not positions:
            problems += self._dark_problems(config)

        for device in self.props:
            if device in nodes and device in config.all_devices:
                continue
            if device not in nodes:
                msg = f"'{device}' is not on the light paths of this profile's channels."
            else:
                msg = f"'{device}' is a part, so it has no settings."
            problems.add(ProfileIssueCode.PROFILE_PROPS_INACTIVE, msg, "props", device)
        for device in self.setup:
            if device not in nodes or device not in config.all_devices:
                msg = f"'{device}' is not a device on the light paths of this profile's channels."
                problems.add(ProfileIssueCode.PROFILE_SETUP_INACTIVE, msg, "setup", device)
        problems += self._power_problems(config, nodes)
        problems += self._timeline_problems(config)
        problems += self._tuning_knob_problems()
        return problems

    def _position_problems(self, config: InstrumentConfig, nodes: set[str]) -> Problems:
        """The problems of the positions: each names a device on the light paths."""
        elements = config.optics.elements()
        problems = Problems()
        for device in self.positions:
            if device not in nodes or device not in elements or device not in config.all_devices:
                msg = f"'{device}' is not a device on the light paths of this profile's channels."
                problems.add(ProfileIssueCode.PROFILE_POSITION_UNEXPECTED, msg, "positions", device)
        return problems

    def _power_problems(self, config: InstrumentConfig, nodes: set[str]) -> Problems:
        """The problems of the powers that the files alone show: each is for a device on the light paths whose power no
        wire sets, and each router sends the light of this profile a different way and has the positions that the powers
        name."""
        wired = {pin.device for pin, wire in self.live_inputs(config).items() if wire.config.kind == "analog"}
        routers = config.optics.routers()
        problems = Problems()
        for device, power in self.power.items():
            if device not in nodes or device not in config.all_devices:
                msg = f"'{device}' is not a device on the light paths of this profile's channels."
                problems.add(ProfileIssueCode.PROFILE_POWER_UNEXPECTED, msg, "power", device)
            elif device in wired:
                msg = f"A wire sets the power of '{device}' in this profile. Change its signal in the timeline."
                problems.add(ProfileIssueCode.PROFILE_POWER_WIRED, msg, "power", device)
            if (router := power.router) is None:
                continue
            if router not in routers or router not in nodes:
                msg = f"'{router}' does not send the light of this profile a different way at each position."
                problems.add(ProfileIssueCode.PROFILE_POWER_NOT_A_CHOICE, msg, "power", device, "router")
                continue
            for mode, level in (("full", power.full), ("dim", power.dim)):
                if isinstance(level, dict) and (unknown := sorted(set(level) - set(routers[router]))):
                    msg = f"'{router}' has no position {', '.join(unknown)} (it has {', '.join(routers[router])})."
                    problems.add(ProfileIssueCode.PROFILE_POWER_NO_SUCH_POSITION, msg, "power", device, mode)
        return problems

    def _channel_problems(self, config: InstrumentConfig) -> Problems:
        """The problems of the channels: a camera is in at most 1 channel, each names a camera and a light source,
        and the light can go from the source to the specimen and from the specimen to the camera, with each device at
        any position."""
        cameras, sources = config.optics.detectors(), config.optics.sources()
        problems = Problems()
        seen: set[DeviceId] = set()
        for name, channel in self.channels.items():
            for camera, light in channel.items():
                where = ("channels", name, camera)
                if camera in seen:
                    msg = f"'{camera}' is in more than 1 channel: image another channel on it in another profile."
                    problems.add(ProfileIssueCode.PROFILE_CHANNEL_CAMERA_REPEATED, msg, *where)
                elif camera not in cameras:
                    msg = f"'{camera}' is not a camera in the optics."
                    problems.add(ProfileIssueCode.PROFILE_CHANNEL_NOT_DETECTOR, msg, *where)
                elif light not in sources:
                    msg = f"'{light}' is not a light source: another part sends light into it."
                    problems.add(ProfileIssueCode.PROFILE_CHANNEL_NOT_SOURCE, msg, *where)
                elif not config.optics.paths_from(light, {}):
                    msg = f"No light path goes from '{light}' to the specimen."
                    problems.add(ProfileIssueCode.PROFILE_CHANNEL_NO_PATH, msg, *where)
                elif not config.optics.paths_to(camera, {}):
                    msg = f"No light path goes from the specimen to '{camera}'."
                    problems.add(ProfileIssueCode.PROFILE_CHANNEL_NO_PATH, msg, *where)
                seen.add(camera)
        return problems

    def _dark_problems(self, config: InstrumentConfig) -> Problems:
        """Each camera that gets no light with the positions of this profile. A device that this profile does not
        set can be at any position: the instrument can set it."""
        problems = Problems()
        for name, channel in self.channels.items():
            for camera, light in channel.items():
                if not config.optics.paths_from(light, self.positions):
                    msg = f"No light from '{light}' reaches the specimen with {self._given()}."
                elif not config.optics.paths_to(camera, self.positions):
                    msg = f"No light goes from the specimen to '{camera}' with {self._given()}."
                else:
                    continue
                problems.add(ProfileIssueCode.PROFILE_CHANNEL_DARK, msg, "channels", name, camera)
        return problems

    def _timeline_problems(self, config: InstrumentConfig) -> Problems:
        problems = Problems()
        for generator, timeline in self.timelines.items():
            if not (wires := config.wiring.outputs(generator)):
                msg = f"'{generator}' sends no wires in 'wiring', so it has nothing to play."
                problems.add(TimelineIssueCode.PROFILE_TIMELINE_NO_WIRES, msg, "timelines", generator)
                continue
            found = timeline.problems(wires)
            if not found.errors():  # the specimens of a wrong timeline would repeat its problems
                found = render(timeline, wires).problems
            problems += found.under("timelines", generator)
        return problems

    def _tuning_knob_problems(self) -> Problems:
        """The knobs that turn no number: the generator has no timeline, the wire no signal, or the signal no such
        field; and each knob on the same number as a knob before it. Each is a warning, so a knob never refuses an
        edit."""
        problems = Problems()
        seen: set[tuple[DeviceId, WireName, TuningField]] = set()
        for index, knob in enumerate(self.tuning_knobs):
            number = (knob.generator, knob.wire, knob.field)
            if (timeline := self.timelines.get(knob.generator)) is None:
                code, msg = (
                    ProfileIssueCode.PROFILE_TUNING_KNOB_NO_TIMELINE,
                    f"'{knob.generator}' has no timeline in this profile.",
                )
            elif (signal := timeline.signals.get(knob.wire)) is None:
                code, msg = (
                    ProfileIssueCode.PROFILE_TUNING_KNOB_NO_SIGNAL,
                    f"'{knob.wire}' has no signal in the timeline of '{knob.generator}'.",
                )
            elif knob.field not in type(signal).model_fields:
                code, msg = (
                    ProfileIssueCode.PROFILE_TUNING_KNOB_NO_FIELD,
                    f"A '{signal.kind}' signal has no '{knob.field}'.",
                )
            elif number in seen:
                code, msg = (
                    ProfileIssueCode.PROFILE_TUNING_KNOB_DUPLICATE,
                    f"A knob before it turns '{knob.field}' of '{knob.wire}' already.",
                )
            else:
                seen.add(number)
                continue
            problems.add(code, msg, "tuning_knobs", index, level=Level.WARNING)
        return problems

    def _given(self) -> str:
        """The positions that this profile sets, as words."""
        given = ", ".join(f"{device} at {value}" for device, value in self.positions.items())
        return given or "the devices at any position"


class ProfileDeviceFields(TypedDict, total=False):
    """Each supplied field replaces that device's entire entry in the profile. Omit
    a field to keep it. To clear an entry, pass empty ``props``, empty ``setup`` or a ``None`` position.
    """

    props: dict[PropertyName, Any]
    position: AxisPosition | None
    setup: list[OperationRequest]


class ProfileFields(TypedDict, total=False):
    """The fields of a profile that an update may change, each one optional. A kind adds its own in a subclass."""

    label: str | None
    desc: str
    tuning_knobs: list[TuningKnob]


TaskId = Annotated[str, identifier("Task id")]


class SpecimenChoice(FrozenModel):
    """The specimen that a task images, as a window chose it from its experiment's specimens: its id, and its name,
    which can name the task's folder. It is a copy: the station does not read the lab."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)


class Task(FrozenModel):
    """1 entry in the plan: the profiles to image, the specimen of the state's experiment that it images, if any, and
    the metadata of its imaging. ``metadata`` fits the state's ``metadata_schema``. A kind of instrument adds its own
    fields in a subclass."""

    id: Annotated[TaskId, Key]
    profiles: Annotated[UniqueList[ProfileId], Field(min_length=1)]
    specimen: SpecimenChoice | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskFields(TypedDict, total=False):
    """The fields of a task that an update may change, each one optional. A task keeps its ``id``, and its metadata
    changes on its own. A kind adds its own fields in a subclass."""

    profiles: UniqueList[ProfileId]
    specimen: SpecimenChoice | None


class StageFollowRule(FrozenModel):
    """Select a discrete device position from a stage coordinate in µm. The thresholds
    in ``at`` divide the axis into regions in ``order``, from lowest to highest.
    """

    axis: SpecimenAxis
    order: Annotated[UniqueList[str], Field(min_length=2)]
    at: list[Annotated[float, Field(allow_inf_nan=False)]] = Field(min_length=1)
    margin: float = Field(default=0, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if any(b <= a for a, b in pairwise(self.at)):
            raise ValueError("Each change point must be past the one before it")
        if len(self.at) != len(self.order) - 1:
            points = len(self.order) - 1
            raise ValueError(f"{len(self.order)} positions need {points} change points, not {len(self.at)}")
        return self

    def position(self, coordinate: float, *, previous: str | None = None) -> str:
        """At a threshold, select the higher region unless hysteresis applies.
        With a known previous position, ``margin`` delays a switch between adjacent
        regions. A jump across multiple thresholds selects the destination immediately.
        """
        index = bisect_right(self.at, coordinate)
        if previous in self.order and abs(index - (before := self.order.index(previous))) == 1:
            point = self.at[min(index, before)]
            stays = coordinate < point + self.margin if index > before else coordinate >= point - self.margin
            if stays:
                index = before
        return self.order[index]


type PositionRule = AxisPosition | StageFollowRule
"""How a device gets its position for every profile: always 1 position, or by following the stage."""

type _DevicePositions = Mapping[DeviceId, AxisPosition]


class ExperimentChoice(FrozenModel):
    """The experiment of the lab that the runs are for, as a window chose it from the lab's list: its id, its name,
    and the folder layout of its project, which names the folders. It is a copy: the station does not read the
    lab."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    folder_layout: FolderLayout


class MetadataSchemaChoice(FrozenModel):
    """The metadata type version of the lab that each task's metadata fits, as a window chose it from the types that
    the station offers: its type, its version, and its JSON Schema, which is for a procedure. It is a copy, like
    :class:`ExperimentChoice`."""

    type_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    body: dict[str, Any]

    @field_validator("body")
    @classmethod
    def _check_body(cls, body: dict[str, Any]) -> dict[str, Any]:
        if MetadataSchema(body).applies_to != "procedure":
            raise ValueError("The metadata schema is not for a procedure.")
        return body


def _general_experiment() -> ExperimentChoice:
    return ExperimentChoice(id=GENERAL_ID, name="General", folder_layout=DEFAULT_FOLDER_LAYOUT)


def _imaging_schema() -> MetadataSchemaChoice:
    return MetadataSchemaChoice(type_id=IMAGING_TYPE_ID, version=1, body=dict(imaging_schema().body))


class InstrumentState(BaseModel, frozen=True):
    """Operator settings and the specimen's task plan, saved together in ``state.json``.
    Instrument defaults use the same schema with specimen-specific fields such as ``plan`` omitted.

    ``experiment`` is the experiment of the lab that the runs are for: its project's folder layout names the folders,
    and the tasks image its specimens. ``metadata_schema`` is the metadata type version of the lab that each task's
    metadata fits; the open instrument checks the metadata. Both are copies that a window sets: the built-in General
    experiment and Imaging type until then. Declare a device
    position here to share a fixed setting or stage-follow rule across profiles. To vary the setting by profile,
    declare it on each profile whose light paths use the device. ``storage`` is where the next run writes: each
    computer's own store until one is chosen.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    experiment: ExperimentChoice = Field(default_factory=_general_experiment)
    metadata_schema: MetadataSchemaChoice = Field(default_factory=_imaging_schema)
    profiles: Mapping[ProfileId, Profile] = Field(min_length=1)
    positions: dict[DeviceId, PositionRule] = Field(default_factory=dict)
    plan: Annotated[Sequence[Task], NotDefault] = Field(default_factory=list)
    storage: StorageSpec = Field(default_factory=StorageSpec)

    @field_validator("plan")
    @classmethod
    def _check_plan(cls, plan: Sequence[Task]) -> Sequence[Task]:
        if duplicates := repeated(task.id for task in plan):
            raise ValueError(f"Task id {', '.join(repr(task_id) for task_id in duplicates)} is already taken.")
        return plan

    @classmethod
    def default_fields(cls) -> frozenset[str]:
        """The fields that can be saved as a default: those with no ``NotDefault`` mark."""
        return frozenset(name for name, field in cls.model_fields.items() if NotDefault not in field.metadata)

    def positions_at(self, stage: Mapping[SpecimenAxis, float], previous: _DevicePositions) -> _DevicePositions:
        """The position of each device in ``positions``, with the stage at ``stage``. ``previous`` gives the positions
        at the stop before, which a device that follows the stage keeps within its margin."""
        found: dict[DeviceId, AxisPosition] = {}
        for device, rule in self.positions.items():
            if isinstance(rule, StageFollowRule):
                before = previous.get(device)
                found[device] = rule.position(stage[rule.axis], previous=before if isinstance(before, str) else None)
            else:
                found[device] = rule
        return found

    def problems(self, config: InstrumentConfig) -> Problems:
        """Check the state against the installed rig. Errors in device positions or
        profiles are fatal because those settings are applied to hardware. A task naming
        a missing profile blocks acquisition and can be repaired on the open instrument.
        """
        problems = self._position_problems(config).under("positions").as_fatal()
        for profile_id, profile in self.profiles.items():
            problems += profile.problems(config).under("profiles", profile_id).as_fatal()
        problems += self._level_problems(config).under("profiles").as_fatal()
        problems += self._magnification_problems(config).under("profiles").as_fatal()
        for index, task in enumerate(self.plan):
            for profile_index, profile_id in enumerate(task.profiles):
                if profile_id not in self.profiles:
                    loc = ("plan", index, "profiles", profile_index)
                    problems.append(
                        Problem.not_configured("Profile", profile_id, code=TaskIssueCode.TASK_PROFILE_MISSING, loc=loc)
                    )
        return problems

    def _position_problems(self, config: InstrumentConfig) -> Problems:
        """The problems of the instrument's own positions: each names a device of the optical graph."""
        elements = config.optics.elements()
        problems = Problems()
        for device in self.positions:
            if device not in elements or device not in config.all_devices:
                problems.add(ProfileIssueCode.POSITIONS_UNEXPECTED, f"'{device}' is not a device of 'optics'.", device)
        return problems

    def _level_problems(self, config: InstrumentConfig) -> Problems:
        """The problems between the instrument's positions and those of the profiles. A device gets its position
        from 1 level only. A device that sends the light a different way at each position, on a profile's light
        paths, gets a position. A device that 1 profile sets, each profile with it on its light paths sets."""
        elements, routers = config.optics.elements(), config.optics.routers()
        in_a_profile = {device for profile in self.profiles.values() for device in profile.positions}
        problems = Problems()
        for profile_id, profile in self.profiles.items():
            nodes = profile.path_nodes(config)
            for device in profile.positions:
                if device in self.positions:
                    msg = f"'{device}' is set in the instrument's positions and in this profile. Set it in 1 place."
                    problems.add(
                        ProfileIssueCode.PROFILE_POSITION_TWO_LEVELS,
                        msg,
                        profile_id,
                        "positions",
                        device,
                    )
            for device in sorted(nodes):
                if device in self.positions or device in profile.positions or device not in elements:
                    continue
                if device in config.all_devices and device in routers:
                    msg = (
                        f"'{device}' is on the light paths of this profile, and no position is given. Give it here, "
                        "or in the instrument's positions."
                    )
                    code = ProfileIssueCode.PROFILE_POSITION_MISSING
                elif device in in_a_profile:
                    msg = f"A different profile sets '{device}', and it is on the light paths of this profile too."
                    code = ProfileIssueCode.PROFILE_POSITION_NOT_IN_ALL_PROFILES
                else:
                    continue
                problems.add(code, msg, profile_id, "positions", device)
        return problems

    def _magnification_problems(self, config: InstrumentConfig) -> Problems:
        """Each camera of a profile gets 1 magnification from the parts between the specimen and the camera. A device
        that follows the stage is checked at each position of its rule."""
        problems = Problems()
        for profile_id, profile in self.profiles.items():
            messages: dict[DeviceId, str] = {}
            for held in self._held_positions():
                for camera in profile.lights():
                    where = {**held, **profile.positions}
                    found = [config.magnification(path, where) for path in config.optics.paths_to(camera, where)]
                    given = sorted({magnification for magnification in found if magnification is not None})
                    if any(magnification is None for magnification in found):
                        msg = f"A light path to '{camera}' has no part that gives a magnification."
                    elif len(given) > 1:
                        shown = " and ".join(f"{magnification:g}x" for magnification in given)
                        msg = f"The light paths to '{camera}' give {len(given)} magnifications: {shown}."
                    else:
                        continue
                    messages.setdefault(camera, msg)
            names = {camera: name for name, channel in profile.channels.items() for camera in channel}
            for camera, msg in messages.items():
                problems.add(
                    ProfileIssueCode.PROFILE_CHANNEL_MAGNIFICATION, msg, profile_id, "channels", names[camera], camera
                )
        return problems

    def _held_positions(self) -> list[dict[DeviceId, AxisPosition]]:
        """Each set of positions that the instrument can give its devices. A device that follows the stage takes
        each position of its rule."""
        choices: list[Sequence[AxisPosition]] = [
            position.order if isinstance(position, StageFollowRule) else [position]
            for position in self.positions.values()
        ]
        return [dict(zip(self.positions, chosen, strict=True)) for chosen in product(*choices)]
