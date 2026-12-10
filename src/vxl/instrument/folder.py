"""Inspect instrument folders before opening hardware."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from pydantic import BaseModel, SerializeAsAny, ValidationError
from rigup.build import import_class
from vxlib.issues import Level, Problem, Problems
from vxlib.reactivity import Readable
from vxlib.schema import FrozenModel

from vxl._utils.files import load_yaml, update_yaml
from vxl.errors import RejectedError, StartupError
from vxl.instrument.base import Instrument
from vxl.instrument.codes import FileIssueCode
from vxl.instrument.config import InstrumentConfig, new_instrument_id
from vxl.instrument.state import InstrumentState
from vxl.records import Records
from vxl.settings import StoreSettings
from vxl.system import System


class FolderFile[T: BaseModel](FrozenModel):
    """Parsed file contents remain available in ``data`` even if model validation fails.

    A missing ``model`` can also mean the file could not be checked against the rig.
    Consult the folder's problems for diagnostics, including checks that ran after the model was built.
    """

    data: Any
    model: SerializeAsAny[T] | None = None


class InstrumentInspection(TypedDict):
    """Each problem's location starts with the file it concerns (``rig``, ``default`` or ``state``)."""

    problems: list[Problem]
    files: NotRequired[dict[str, FolderFile[Any]]]


@dataclass(frozen=True)
class InstrumentFolder[C: InstrumentConfig, S: InstrumentState]:
    """A snapshot of an instrument's files. The ``target`` in ``rig.yaml`` selects the
    instrument kind and its config and state models.

    A missing ``default.yaml`` is validated as an empty mapping. When ``state.json`` is
    missing, the instrument starts from those defaults.
    """

    home: Path
    kind: type[Instrument[C, S]] | None
    rig: FolderFile[C]
    default: FolderFile[S]
    state: FolderFile[S]
    problems: Problems

    @property
    def name(self) -> str:
        """The folder name with its ``.voxel`` suffix removed, even if the rig cannot be read."""
        return self.home.stem

    @property
    def ok(self) -> bool:
        """Whether the file checks allow construction. Hardware checks run when the instrument opens."""
        return self.rig.model is not None and self.default.model is not None and not self.problems.fatal()

    def inspection(self, *, files: bool = False) -> InstrumentInspection:
        """Return problems alone by default. Pass ``files=True`` to include parsed contents and models."""
        found = InstrumentInspection(problems=list(self.problems))
        if files:
            found["files"] = {"rig": self.rig, "default": self.default, "state": self.state}
        return found

    @staticmethod
    def read(home: Path | str) -> "InstrumentFolder[Any, Any]":
        """Read all three files and collect problems even if one file is unreadable.

        The defaults and saved state can be validated once the rig model exists. Rig and
        default problems are fatal. A saved state that fails to parse or validate against
        its schema also blocks construction. Once parsed into a model, the state's checks
        against the rig keep their own severity.
        """
        home = Path(home)
        rig, problems = _load(home / "rig.yaml", "rig", FileIssueCode.RIG_LOAD)
        if rig is None and not problems:
            problems.add(FileIssueCode.RIG_MISSING, f"No instrument file found at {home / 'rig.yaml'}", "rig")
        default, default_problems = _load(home / "default.yaml", "default", FileIssueCode.DEFAULT_LOAD, missing={})
        state, state_problems = _load(home / "state.json", "state", FileIssueCode.STATE_LOAD)

        kind: type[Instrument[Any, Any]] | None = None
        config: InstrumentConfig | None = None
        default_model: InstrumentState | None = None
        state_model: InstrumentState | None = None
        if rig is not None:
            try:
                kind = InstrumentFolder._kind(rig)
            except ValueError as error:
                problems.add(FileIssueCode.RIG_TARGET, str(error), "rig", "target")
        if kind is not None:
            config, found = _validate(rig, kind.config_cls, "rig")
            problems += found
        if config is not None:
            problems += config.problems().under("rig")
        problems = problems.as_fatal()
        problems += default_problems.as_fatal()
        if kind is not None and config is not None and default is not None:
            default_model, found = _validate(default, kind.state_cls, "default")
            problems += found.as_fatal()
            if default_model is not None:
                for name in sorted(default_model.model_fields_set - default_model.default_fields()):
                    msg = f"'{name}' is not saved as a default."
                    problems.add(FileIssueCode.DEFAULT_NOT_DEFAULT, msg, "default", name, level=Level.FATAL)
                problems += default_model.problems(config).under("default").as_fatal()
        problems += state_problems.as_fatal()
        if kind is not None and config is not None and state is not None:
            state_model, found = _validate(state, kind.state_cls, "state")
            problems += found.as_fatal()
            if state_model is not None:
                problems += state_model.problems(config).under("state")
        return InstrumentFolder(
            home,
            kind,
            FolderFile(data=rig, model=config),
            FolderFile(data=default, model=default_model),
            FolderFile(data=state, model=state_model),
            problems,
        )

    @staticmethod
    def create(template: Mapping[str, Any], name: str, into: Path | str) -> "InstrumentFolder[Any, Any]":
        """Create ``<into>/<name>.voxel`` and inspect the files written there.

        The template must contain exactly ``rig`` and ``default``. The rig has no ``id`` and
        no ``name``: a new ID is written here, and the name is the folder's. An existing destination
        raises :class:`RejectedError`. Validation runs after writing, so a folder with
        problems stays on disk for inspection and correction.
        """
        if set(template) != {"rig", "default"}:
            raise RejectedError("a template has 2 keys: 'rig' and 'default'")
        rig = template["rig"]
        if given := sorted({"id", "name"} & set(rig)):
            raise RejectedError(f"a template has no {' and no '.join(given)}")
        home = Path(into) / f"{name}.voxel"
        if home.exists():
            raise RejectedError(f"Instrument '{name}' already exists at {home}")
        home.mkdir(parents=True)
        update_yaml(home / "rig.yaml", {"id": new_instrument_id(), **rig})
        update_yaml(home / "default.yaml", template["default"])
        return InstrumentFolder.read(home)

    def instrument(
        self,
        *,
        records: Records,
        system: System,
        stores: Readable[Mapping[str, StoreSettings]] | None = None,
    ) -> Instrument[C, S]:
        """Construct the configured instrument without opening hardware.

        A failed :attr:`ok` check raises :class:`StartupError`. Nonfatal problems alone
        allow construction. Its runs can write to ``stores``. A rig with no ``id``
        gets a new one written into ``rig.yaml`` first.
        """
        if self.kind is None:
            raise StartupError(self.problems)
        if self.rig.model is not None and self.rig.model.id is None:
            update_yaml(self.home / "rig.yaml", {"id": new_instrument_id()})
            again = InstrumentFolder.read(self.home)
            return again.instrument(records=records, system=system, stores=stores)
        return self.kind(self, records=records, system=system, stores=stores)

    @staticmethod
    def _kind(rig: object) -> type[Instrument[Any, Any]]:
        target = rig.get("target") if isinstance(rig, dict) else None
        if not isinstance(target, str):
            raise ValueError("rig.yaml names no target")
        kind = import_class(target, Instrument)
        if not hasattr(kind, "config_cls"):
            raise ValueError(f"'{target}' names no config and state classes")
        return kind


def _load(
    path: Path, source: str, code: FileIssueCode, *, missing: Mapping[str, Any] | None = None
) -> tuple[Any, Problems]:
    try:
        return load_yaml(path), Problems()
    except FileNotFoundError:
        return missing, Problems()
    except Exception as error:
        found = Problems()
        found.add(code, str(error), source)
        return None, found


def _validate[T: BaseModel](data: Any, model: type[T], source: str) -> tuple[T | None, Problems]:
    try:
        return model.model_validate(data), Problems()
    except ValidationError as error:
        return None, Problems.from_validation(error, source)


__all__ = ["FolderFile", "InstrumentFolder", "InstrumentInspection"]
