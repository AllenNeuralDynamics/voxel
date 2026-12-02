"""Persist instrument edits in ``state.json`` and reusable defaults in ``default.yaml``."""

import asyncio
import shutil
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from vxlib.history import Change
from vxlib.issues import KeyPath, Problems
from vxlib.reactivity import Cell, Readable, Subscribable

from vxl._utils.files import atomic_write, update_yaml
from vxl.instrument.codes import ProfileIssueCode
from vxl.instrument.config import InstrumentConfig
from vxl.instrument.state import InstrumentState
from vxl.station.errors import RejectedError


class Absent(Enum):
    """A missing mapping key. Passing :data:`ABSENT` to :meth:`InstrumentStore.update` removes the key."""

    ABSENT = "absent"


ABSENT = Absent.ABSENT


@dataclass(frozen=True)
class Merge:
    """Add or replace the named keys in a single mapping. Nested values are replaced whole.

    The parent path must exist. A missing final key is created with these values.
    """

    values: Mapping[str, Any]


type StateValues = Mapping[KeyPath, Any]

type StateChange = Change[dict[KeyPath, Any]]


class InstrumentStore[S: InstrumentState](Subscribable[S]):
    """Write each accepted state change to ``state.json`` before notifying subscribers.

    Both :meth:`set` and :meth:`update` validate the whole state. A schema violation or a new
    rig error raises :class:`RejectedError`. An existing rig error at the same location with
    the same code allows unrelated edits, so a stale plan can be repaired incrementally.
    If the validated state equals the current state, the store skips the write and notification.
    """

    DEFAULT_BACKUPS = 5

    def __init__(self, home: Path, config: InstrumentConfig, default: S, state: S) -> None:
        super().__init__()
        self._home = home
        self._config = config
        self._value = state
        saved = home / "state.json"
        self._last_modified = datetime.fromtimestamp(saved.stat().st_mtime, tz=UTC) if saved.is_file() else None
        self._default: Cell[S] = Cell(default)
        self._lock = asyncio.Lock()

    @property
    def home(self) -> Path:
        return self._home

    @property
    def config(self) -> InstrumentConfig:
        return self._config

    @property
    def default_state(self) -> Readable[S]:
        return self._default

    @property
    def value(self) -> S:
        """The current state, which can come from defaults before the first save."""
        return self._value

    @property
    def last_modified(self) -> datetime | None:
        """UTC time of the last ``state.json`` save, or ``None`` before the first save."""
        return self._last_modified

    async def set(self, candidate: S) -> None:
        """Replace the entire current state with ``candidate``."""
        async with self._lock:
            await self._commit(candidate.model_dump())

    async def update(self, values: StateValues) -> StateChange:
        """Apply the paths in mapping order and validate the resulting state once.

        All parent paths must exist. At a mapping key, :data:`ABSENT` requests deletion
        and :class:`Merge` updates individual entries. Each path records its value just
        before its edit and its value in the final validated state. A missing key is
        recorded as :data:`ABSENT`.
        """
        async with self._lock:
            data = self._value.model_dump()
            before: dict[KeyPath, Any] = {}
            for path, value in values.items():
                parent, key, before[path] = self._find(data, path)
                match value, before[path]:
                    case Absent(), _:
                        parent.pop(key, None)
                    case Merge(), Absent():
                        parent[key] = dict(value.values)
                    case Merge(), dict() as current:
                        parent[key] = current | dict(value.values)
                    case Merge(), _:
                        problems = Problems()
                        msg = f"'{'.'.join(map(str, path))}' holds no keys to merge into."
                        problems.add(ProfileIssueCode.STATE_NOT_A_DICT, msg, *path)
                        raise RejectedError(str(problems), problems)
                    case _:
                        parent[key] = value
            await self._commit(data)
            saved = self._value.model_dump()
            return Change(before=before, after={path: self._find(saved, path)[2] for path in values})

    async def save_as_default_state(self, paths: Collection[KeyPath] | None = None) -> None:
        """Copy the selected values from the current state into ``default.yaml``.

        Omitting ``paths`` selects every field eligible for defaults. Selecting an ineligible
        field such as ``plan`` raises :class:`RejectedError`. A selected mapping key missing
        from the current state is removed from the defaults. Changed defaults must pass all
        rig error checks. Before replacing an existing file, the store backs it up in
        ``backups/``, keeping up to ``DEFAULT_BACKUPS`` copies.
        """
        paths = self._default_paths(paths, "save as default")
        async with self._lock:
            data, state = self._default.value.model_dump(), self._value.model_dump()
            for path in paths:
                parent, key, _ = self._find(data, path)
                value = self._find(state, path)[2]
                if isinstance(value, Absent):
                    parent.pop(key, None)
                else:
                    parent[key] = value
            try:
                default = self._default.value.model_validate(data)
            except ValidationError as exc:
                problems = Problems.from_validation(exc)
                raise RejectedError(f"Cannot save as default: {problems}", problems) from exc
            if default == self._default.value:
                return
            if found := default.problems(self._config).errors():
                raise RejectedError(f"Cannot save as default: {found}", found)
            saved = default.model_dump(mode="json", exclude_none=True, include=set(default.default_fields()))
            await asyncio.to_thread(self._write_default, saved)
            await self._default.set(default)

    def default_values(self, paths: Collection[KeyPath] | None = None) -> dict[KeyPath, Any]:
        """Read values for restoring selected paths with :meth:`update`.

        Omit ``paths`` to restore all eligible fields. A missing final mapping key yields
        :data:`ABSENT`, so restoring it removes that key from the current state.
        """
        default = self._default.value.model_dump()
        return {path: self._find(default, path)[2] for path in self._default_paths(paths, "restore")}

    def _default_paths(self, paths: Collection[KeyPath] | None, action: str) -> list[KeyPath]:
        allowed = self._value.default_fields()
        if paths is None:
            return [(field,) for field in sorted(allowed)]
        found = [tuple(path) for path in paths]
        if unknown := sorted({str(path[0]) if path else "" for path in found if not path or path[0] not in allowed}):
            raise RejectedError(f"Cannot {action}: {unknown} cannot be a default")
        return found

    def _write_default(self, data: Mapping[str, Any]) -> None:
        current = self._home / "default.yaml"
        if current.is_file():
            backups = self._home / "backups"
            backups.mkdir(exist_ok=True)
            shutil.copy2(current, backups / self._backup_name())
            for old in sorted(backups.glob("default-*.yaml"))[: -self.DEFAULT_BACKUPS]:
                old.unlink()
        update_yaml(current, data)

    def _backup_name(self) -> str:
        return f"default-{datetime.now().astimezone():%Y-%m-%dT%H-%M-%S}.yaml"

    @staticmethod
    def _find(data: Any, path: KeyPath) -> tuple[Any, str | int, Any]:
        """Return the parent, final key and current value. Only a missing final mapping key yields :data:`ABSENT`."""
        *parents, last = path
        try:
            for key in parents:
                data = data[key]
            value = data.get(last, ABSENT) if isinstance(data, dict) else data[last]
        except (KeyError, IndexError, TypeError) as error:
            problems = Problems()
            problems.add(ProfileIssueCode.STATE_MISSING, f"Nothing at '{'.'.join(map(str, path))}'.", *path)
            raise RejectedError(str(problems), problems) from error
        return data, last, value

    async def _commit(self, data: dict[str, Any]) -> None:
        try:
            validated = self._value.model_validate(data)
        except ValidationError as exc:
            problems = Problems.from_validation(exc)
            raise RejectedError(str(problems), problems) from exc
        if validated == self._value:
            return
        # Only an error that the edit adds refuses it: a task gone stale, such as after a change of the rig, must not
        # block every other edit, nor its own fix.
        before = {(found.code, found.loc) for found in self._value.problems(self._config).errors()}
        if found := Problems(p for p in validated.problems(self._config).errors() if (p.code, p.loc) not in before):
            raise RejectedError(str(found), found)
        await asyncio.to_thread(
            atomic_write, self._home / "state.json", validated.model_dump_json(indent=2, exclude_none=True)
        )
        self._value = validated
        self._last_modified = datetime.now(tz=UTC)
        await self._notify(validated)
