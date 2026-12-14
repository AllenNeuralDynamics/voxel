"""Where acquisitions write: the storage that a person asks for, the templates that name its folders, the places
where each image lands, and the space a run needs on each disk."""

import datetime as dt
import re
import string
from collections.abc import Mapping
from enum import StrEnum
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self

from pydantic import Field
from vxlib.schema import FrozenModel

from vxl_core.devices.base import DeviceId
from vxl_core.metadata import VOXEL

if TYPE_CHECKING:
    from vxl_core.devices.camera.base import CameraSizing


class StoreAddress(FrozenModel):
    """Where an S3 store is: its ``endpoint`` and ``region``, both ``None`` for AWS."""

    endpoint: str | None = None
    region: str | None = None


class RemoteTarget(FrozenModel):
    """Select a store of the lab by ``store`` and supply the bucket or bucket/prefix in ``root``. A window fills in
    ``address`` from the lab's stores when it chooses the store, so each writer's computer needs only its keys; a
    writer refuses a target without it. With ``stage`` enabled, each writer uses its machine's scratch disk before
    uploading."""

    store: str = Field(min_length=1)
    root: str = Field(min_length=1)
    stage: bool = False
    address: StoreAddress | None = None


class StorageSpec(FrozenModel):
    """Where an acquisition writes: each computer's own storage root, or ``remote``. It holds no machine's paths, so
    every computer resolves it to its own; the folders under it come from :class:`PathTemplate`."""

    remote: RemoteTarget | None = None


class PathTemplate:
    """Text that names folders, with ``{name}`` places that :meth:`fill` fills in from values. ``/`` divides it into
    levels, and a dotted name reaches into a group of values. A filled-in value has each run of characters other than
    letters, digits, ``.``, ``_`` and ``-`` replaced by ``-``, so it never adds a level. An empty value takes 1
    separator next to it along, the one before it first, and a level left empty is dropped. Only
    ``{__start_time__}`` takes a format: time codes that every platform has, such as ``{__start_time__:%Y-%m-%d}``;
    without one it is ``%Y%m%d-%H%M%S``. Raises :class:`ValueError` for text that is not a template."""

    START_TIME = "__start_time__"
    ACQUISITION = "__acquisition__"
    INSTRUMENT = "__instrument__"
    TASK = "__task__"
    SPECIMEN = "__specimen__"
    """The name of a task's specimen: empty for a task without one."""
    RUN_VALUES = frozenset({START_TIME, ACQUISITION, INSTRUMENT})
    """The values of a run that every template may use: when it started, its name, and the instrument."""
    RUN_FOLDER = "{__instrument__}_{__start_time__}_{__acquisition__}"
    """The folder of a run in Voxel's built-in Default folder layout."""
    TIME_FORMAT = "%Y%m%d-%H%M%S"
    MAX_LEVEL_BYTES = 255
    """The longest folder name that common file systems take."""

    # The codes of the C89 standard, which every platform's strftime has.
    _TIME_CODES = frozenset("aAbBcdHIjmMpSUwWxXyYZ%")
    _SEPARATORS = "_-."
    _UNSAFE = re.compile(r"[^\w.-]+")

    def __init__(self, text: str) -> None:
        self.text = text
        self._levels: list[list[str | tuple[str, str]]] = [[]]
        try:
            parsed = list(string.Formatter().parse(text))
        except ValueError as error:
            raise ValueError(f"{text!r} is not a template.") from error
        for literal, name, given, conversion in parsed:
            spec = given or ""
            first, *rest = literal.split("/")
            self._levels[-1].append(first)
            self._levels += [list[str | tuple[str, str]]([part]) for part in rest]
            if name is None:
                continue
            if not name or not all(part.isidentifier() for part in name.split(".")):
                raise ValueError(f"{text!r}: {{{name}}} is not a name")
            if conversion is not None:
                raise ValueError(f"{text!r}: {{{name}!{conversion}}} takes no conversion")
            if spec and name != self.START_TIME:
                raise ValueError(f"{text!r}: only {{{self.START_TIME}}} takes a format, not {{{name}}}")
            if bad := sorted(set(re.findall(r"%(.)", spec)) - self._TIME_CODES):
                raise ValueError(f"{text!r}: time codes {', '.join('%' + code for code in bad)} differ by platform")
            self._levels[-1].append((name, spec))
        for level in self._levels:
            if all(isinstance(piece, str) for piece in level) and "".join(map(str, level)) in ("", ".", ".."):
                raise ValueError(f"{text!r} has a level that names no folder")

    @property
    def names(self) -> frozenset[str]:
        """Each name it fills in, dotted as written."""
        return frozenset(piece[0] for level in self._levels for piece in level if isinstance(piece, tuple))

    @property
    def depth(self) -> int:
        """How many levels it has."""
        return len(self._levels)

    def fill(self, values: Mapping[str, Any], placeholders: Mapping[str, str] | None = None) -> PurePosixPath:
        """The folders that ``values`` fill it in to. ``values[START_TIME]`` is a :class:`datetime.datetime`; a name
        that ``values`` lacks is empty. A name in ``placeholders`` shows its text there as written, such as
        ``{start time}`` for a value that is not known yet."""
        folders = [folder for level in self._levels if (folder := self._fill_level(level, values, placeholders or {}))]
        return PurePosixPath(*folders)

    def _fill_level(
        self, level: list[str | tuple[str, str]], values: Mapping[str, Any], placeholders: Mapping[str, str]
    ) -> str:
        pieces = [
            piece if isinstance(piece, str) else placeholders.get(piece[0]) or self._value(piece, values)
            for piece in level
        ]
        kinds = [isinstance(piece, str) for piece in level]
        for at, piece in enumerate(pieces):
            if kinds[at] or piece:
                continue
            before = next((i for i in range(at - 1, -1, -1) if kinds[i]), None)
            after = next((i for i in range(at + 1, len(pieces)) if kinds[i]), None)
            if before is not None and pieces[before][-1:] in tuple(self._SEPARATORS):
                pieces[before] = pieces[before][:-1]
            elif after is not None and pieces[after][:1] in tuple(self._SEPARATORS):
                pieces[after] = pieces[after][1:]
        return "".join(pieces)

    def _value(self, place: tuple[str, str], values: Mapping[str, Any]) -> str:
        name, spec = place
        found: Any = values
        for part in name.split("."):
            found = found.get(part) if isinstance(found, Mapping) else None
        if isinstance(found, dt.datetime):
            text = found.strftime(spec or self.TIME_FORMAT)
        elif isinstance(found, list | tuple):
            text = "-".join(str(item) for item in found)
        else:
            text = "" if found is None else str(found)
        return self._UNSAFE.sub("-", text).strip("-.")


DEFAULT_LAYOUT_ID = "voxel-default"
"""The id of the built-in Default folder layout."""


DEFAULT_TASK_FOLDER = "{__task__}"


class FolderLayout(FrozenModel):
    """How an acquisition names its folders, as :class:`PathTemplate` text. ``run_folder`` names the acquisition's
    folder under the storage root: 1 level of the acquisition's values, with ``{__start_time__}`` so that each has its
    own folder. ``task_folder`` names the folder of each task inside it: the acquisition's values, ``{__task__}``,
    ``{__specimen__}`` and the fields of the task's metadata, dotted into groups. A lab keeps its layouts as rows."""

    id: str
    name: str = Field(min_length=1)
    run_folder: str
    task_folder: str
    created_at: int
    created_by: str
    archived_at: int | None = None


DEFAULT_FOLDER_LAYOUT = FolderLayout(
    id=DEFAULT_LAYOUT_ID,
    name="Default",
    run_folder=PathTemplate.RUN_FOLDER,
    task_folder=DEFAULT_TASK_FOLDER,
    created_at=0,
    created_by=VOXEL,
    archived_at=None,
)
"""The built-in Default folder layout: the layout of the General project."""


class StorageSpace(FrozenModel):
    """Uncompressed image bytes and peak disk space needed by cameras writing to the same disk on the same host.
    Direct object-store writes have no local disk and report -1 for free bytes."""

    host: str
    disk: str | None
    cameras: list[DeviceId]
    raw_bytes: int = Field(ge=0)
    needed_bytes: int = Field(ge=0)
    free_bytes: int

    @property
    def fits(self) -> bool:
        """Unknown capacity passes the preflight check. A false result means a measured disk has too little space."""
        return self.free_bytes < 0 or self.needed_bytes <= self.free_bytes

    @classmethod
    def of(cls, sizings: Mapping[DeviceId, "CameraSizing"]) -> list[Self]:
        groups: dict[tuple[str, str | None], list[DeviceId]] = {}
        for camera, sizing in sizings.items():
            groups.setdefault((sizing.host, sizing.disk), []).append(camera)
        return [
            cls(
                host=host,
                disk=disk,
                cameras=cameras,
                raw_bytes=sum(sizings[camera].raw_bytes for camera in cameras),
                needed_bytes=sum(sizings[camera].needed_bytes for camera in cameras),
                free_bytes=sizings[cameras[0]].free_bytes,
            )
            for (host, disk), cameras in groups.items()
        ]


class LocationRole(StrEnum):
    """What a location is for: written first and copied later, the final place, or a copy."""

    STAGING = "staging"
    DESTINATION = "destination"
    REPLICA = "replica"


class LocationStatus(StrEnum):
    """Whether an image is complete at a location: still being written, closed with every frame it collected
    written, or not known to be complete because its writer never closed it."""

    WRITING = "writing"
    AVAILABLE = "available"
    FAILED = "failed"


class LocalLocation(FrozenModel):
    """An image as a path on 1 computer."""

    kind: Literal["local"] = "local"
    role: LocationRole
    host: str = Field(min_length=1)
    path: str = Field(min_length=1)


class ObjectLocation(FrozenModel):
    """An image as a key in an object store, which a computer reaches through its configured store."""

    kind: Literal["object"] = "object"
    role: LocationRole
    host: str = Field(min_length=1)
    store: str = Field(min_length=1)
    bucket: str = Field(min_length=1)
    key: str = Field(min_length=1)


type ImageLocation = Annotated[LocalLocation | ObjectLocation, Field(discriminator="kind")]
"""1 place where an image is."""
