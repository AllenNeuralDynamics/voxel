"""Inspect instrument folders before opening hardware."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError
from rigup.build import import_class
from vxlib.domain.inspection import FolderFile, InstalledInstrument, InstrumentInspection
from vxlib.files import YamlDocument
from vxlib.issues import Level, Problem, Problems, RejectedError
from vxlib.schema import new_id

from vxl.acquisition import AcquisitionRecorder
from vxl.errors import StartupError
from vxl.instrument.base import Instrument
from vxl.instrument.codes import FileIssueCode
from vxl.instrument.config import InstrumentConfig
from vxl.instrument.state import InstrumentState
from vxl.machine import Machine

_IDENTITY = TypeAdapter(InstalledInstrument)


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

    @staticmethod
    def identify(home: Path) -> InstalledInstrument:
        """Read only the rig's identity without importing the instrument or checking its state."""
        rig, _ = _load(home / "rig.yaml", "rig", FileIssueCode.RIG_LOAD)
        if isinstance(rig, Mapping):
            try:
                return _IDENTITY.validate_python({"id": rig.get("id"), "group": rig.get("group")})
            except ValidationError:
                pass
        return InstalledInstrument(id=None, group=None)

    def inspection(self) -> InstrumentInspection:
        """Return the files and the problems found while reading them together."""
        rig = self.rig.model
        return InstrumentInspection(
            id=rig.id if rig else None,
            group=rig.group if rig else None,
            problems=list(self.problems),
            files={"rig": self.rig, "default": self.default, "state": self.state},
        )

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
            problems.add(FileIssueCode.RIG_MISSING, f"No instrument file found at {home / 'rig.yaml'}.", "rig")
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
                msg = "rig.yaml does not name an instrument kind that Voxel can load."
                where = ("rig", "target")
                problems.append(Problem.from_error(error, code=FileIssueCode.RIG_TARGET, msg=msg, loc=where))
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
            raise RejectedError("A template has 2 keys: 'rig' and 'default'.")
        rig = template["rig"]
        if given := sorted({"id", "name"} & set(rig)):
            raise RejectedError(f"A template has no {' and no '.join(given)}.")
        home = Path(into) / f"{name}.voxel"
        if home.exists():
            raise RejectedError(f"Instrument '{name}' already exists at {home}.")
        home.mkdir(parents=True)
        YamlDocument.of({"id": new_id(), **rig}, "rig.yaml").write(home / "rig.yaml")
        YamlDocument.of(template["default"], "default.yaml").write(home / "default.yaml")
        return InstrumentFolder.read(home)

    def instrument(
        self,
        *,
        recorder: AcquisitionRecorder,
        machine: Machine,
    ) -> Instrument[C, S]:
        """Construct the configured instrument without opening hardware.

        A failed :attr:`ok` check raises :class:`StartupError`. Nonfatal problems alone
        allow construction. A rig with no ``id`` gets a new one written into ``rig.yaml`` first.
        """
        if self.kind is None:
            raise StartupError(self.problems)
        if self.rig.model is not None and self.rig.model.id is None:
            rig = YamlDocument.read(self.home / "rig.yaml")
            rig.with_data({"id": new_id(), **rig.data}).write(self.home / "rig.yaml")
            again = InstrumentFolder.read(self.home)
            return again.instrument(recorder=recorder, machine=machine)
        return self.kind(self, recorder=recorder, machine=machine)

    @staticmethod
    def _kind(rig: object) -> type[Instrument[Any, Any]]:
        target = rig.get("target") if isinstance(rig, dict) else None
        if not isinstance(target, str):
            raise ValueError("rig.yaml names no target.")
        kind = import_class(target, Instrument)
        if not hasattr(kind, "config_cls"):
            raise ValueError(f"'{target}' names no config and state classes.")
        return kind


def _load(
    path: Path, source: str, code: FileIssueCode, *, missing: Mapping[str, Any] | None = None
) -> tuple[Any, Problems]:
    try:
        return YamlDocument.read(path).data, Problems()
    except FileNotFoundError:
        return missing, Problems()
    except Exception as error:
        return None, Problems([Problem.from_error(error, code=code, msg=f"{path.name} cannot be read.", loc=(source,))])


def _validate[T: BaseModel](data: Any, model: type[T], source: str) -> tuple[T | None, Problems]:
    try:
        return model.model_validate(data), Problems()
    except ValidationError as error:
        return None, Problems.from_validation(error, source)


__all__ = ["FolderFile", "InstrumentFolder", "InstrumentInspection"]
