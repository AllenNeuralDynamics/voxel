"""The contents and validation results of an instrument folder."""

from typing import Any, TypedDict

from pydantic import BaseModel, SerializeAsAny

from vxlib.issues import Problem
from vxlib.schema import FrozenModel, RandomId


class FolderFile[T: BaseModel](FrozenModel):
    """Parsed file contents remain available in ``data`` even if model validation fails.

    A missing ``model`` can also mean the file could not be checked against the rig.
    Consult the folder's problems for diagnostics, including checks that ran after the model was built.
    """

    data: Any
    model: SerializeAsAny[T] | None = None


class InstalledInstrument(TypedDict):
    """Identity from rig.yaml. A folder remains discoverable even if its rig is unreadable."""

    id: RandomId | None
    group: str | None


class InstrumentFiles(TypedDict):
    rig: FolderFile[Any]
    default: FolderFile[Any]
    state: FolderFile[Any]


class InstrumentInspection(InstalledInstrument):
    """Each problem's location starts with the key of the file it concerns."""

    problems: list[Problem]
    files: InstrumentFiles
