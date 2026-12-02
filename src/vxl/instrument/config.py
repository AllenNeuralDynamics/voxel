"""The hardware and optical layout shared by all profiles in an instrument folder."""

import secrets
from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import (
    ConfigDict,
    Field,
    field_validator,
)
from rigup.config import RigConfig
from vxlib.issues import Problem, Problems
from vxlib.schema import FrozenModel
from vxlib.vector import Span, Vec3D

from vxl.devices.base import DeviceId
from vxl.instrument.codes import FileIssueCode
from vxl.optics import SPECIMEN, AxisPosition, LightPath, OpticalGraph, SpecimenAxis
from vxl.wiring import Wiring

_ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
"""Crockford's base32 in lowercase: digits and letters without i, l, o and u, which are easy to misread."""

InstrumentId = Annotated[str, Field(pattern=f"^[0-7][{_ID_ALPHABET}]{{25}}$")]
"""128 random bits in 26 characters, safe in URLs and file names."""

InstrumentModel = Annotated[str, Field(min_length=1, max_length=64)]
"""The lab's own label for the kind of instrument, such as ``exaSPIM`` or ``exaspim.v2``."""

InstrumentTarget = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")]
"""The class that runs the instrument, as a dotted path such as ``vxl_instruments.spim.Microscope``."""


def new_instrument_id() -> str:
    value = secrets.randbits(128)
    return "".join(_ID_ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))


class _NotDefault:
    def __repr__(self) -> str:
        return "NotDefault"


NotDefault = _NotDefault()
"""Mark a specimen-specific state field with ``Annotated`` to exclude it from saved instrument defaults."""


# === Stage and Specimen space ===


class StageAxis(FrozenModel):
    """Assign a stage device to a specimen axis. An optional ``specimen`` range in µm
    restricts imaging within the device's travel limits.
    """

    device: DeviceId
    specimen: Span | None = None

    @field_validator("specimen")
    @classmethod
    def _spans(cls, value: Span | None) -> Span | None:
        if value is not None and value.length == 0:
            raise ValueError(f"'specimen' needs 2 different numbers, got {list(value)}")
        return value


class Stage(FrozenModel):
    """Map specimen coordinates to the devices that move the stage."""

    x: StageAxis
    y: StageAxis
    z: StageAxis

    @staticmethod
    def axes() -> tuple[SpecimenAxis, ...]:
        return ("x", "y", "z")

    def axis(self, axis: SpecimenAxis) -> StageAxis:
        return getattr(self, axis)

    def device(self, axis: SpecimenAxis) -> DeviceId:
        return self.axis(axis).device

    def devices(self) -> dict[SpecimenAxis, DeviceId]:
        return {axis: self.device(axis) for axis in self.axes()}


_RESERVED_PREFIX = "__"  # the names of the devices that Voxel adds to a rig itself


# === Instrument config ===


class InstrumentConfig(RigConfig, frozen=True):
    """The installation described by ``rig.yaml``. Its ID is written into the file when the instrument is created, or
    the first time it opens; the instrument's name is its folder's name. ``target`` selects the instrument class.
    Optical paths take their filter bands and objective magnifications from the parts installed on the rig.

    For devices on the active profile's light paths, ``autosave`` selects which operator
    property edits are saved back to that profile. Use ``*`` for all writable properties.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: InstrumentId | None = Field(
        default=None, description="Voxel assigns this ID. Keep it when renaming or moving the instrument folder."
    )
    model: InstrumentModel | None = Field(
        default=None, description="The lab's label for the instrument model (1 to 64 characters)."
    )
    target: InstrumentTarget = Field(description="Dotted Python path to the instrument class that reads this file.")
    stage: Stage
    wiring: Wiring = Field(default_factory=lambda: Wiring({}))
    optics: OpticalGraph
    autosave: dict[DeviceId, Literal["*"] | list[str]] = Field(
        default_factory=dict,
        description="For each device on the active profile's light paths, list the properties to save after "
        "an operator edit. Use `'*'` for all writable properties.",
    )

    def problems(self) -> Problems:
        """Check device and part references against the rig declaration. Pin capabilities are checked at open."""
        devices, parts = self.all_devices, self.parts
        problems = self._name_problems()
        problems += self.wiring.problems(devices=devices, parts=parts).under("wiring")
        problems += self.optics.problems(devices=devices, parts=parts).under("optics")
        return problems

    def magnification(self, path: LightPath, positions: Mapping[str, AxisPosition]) -> float | None:
        """See :meth:`OpticalGraph.magnification`."""
        return self.optics.magnification(path, positions, self.parts)

    def camera_axes(self, camera: DeviceId, positions: Mapping[str, AxisPosition]) -> tuple[Vec3D, Vec3D]:
        """See :meth:`OpticalGraph.camera_axes`."""
        return self.optics.camera_axes(camera, positions, self.parts)

    def band(self, path: LightPath, positions: Mapping[str, AxisPosition]) -> tuple[float | None, float | None] | None:
        """See :meth:`OpticalGraph.band`."""
        return self.optics.band(path, positions, self.parts)

    def _name_problems(self) -> Problems:
        problems = Problems(
            Problem.not_configured("Device", device, code=FileIssueCode.RIG_STAGE_DEVICE_MISSING, loc=("stage", axis))
            for axis, device in self.stage.devices().items()
            if device not in self.all_devices
        )
        problems += Problems(
            Problem.not_configured(
                "Device", device, code=FileIssueCode.RIG_AUTOSAVE_DEVICE_MISSING, loc=("autosave", device)
            )
            for device in self.autosave
            if device not in self.all_devices
        )
        if SPECIMEN in self.all_devices or SPECIMEN in self.parts:
            msg = "'specimen' names the node where the 2 sides of the optical graph meet, so no device or part has it."
            problems.add(FileIssueCode.RIG_RESERVED_NAME, msg, *self.component_location(SPECIMEN))
        for name in (*self.all_devices, *self.parts):
            if name.startswith(_RESERVED_PREFIX):
                msg = f"'{name}' starts with '{_RESERVED_PREFIX}', which names the devices that Voxel adds to a rig."
                problems.add(FileIssueCode.RIG_RESERVED_NAME, msg, *self.component_location(name))
        return problems
