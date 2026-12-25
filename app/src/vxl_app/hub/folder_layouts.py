"""Immutable run and task folder templates."""

from typing import Self

from pydantic import Field, model_validator
from vxlib.domain.storage import DEFAULT_FOLDER_LAYOUT, FolderLayout, PathTemplate
from vxlib.issues import RejectedError
from vxlib.schema import FrozenModel, RandomId, new_id
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import now
from vxl_app.hub import SeedRow

FOLDER_LAYOUTS_SQL = """
CREATE TABLE folder_layouts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(name) > 0),
    run_folder TEXT NOT NULL CHECK (length(run_folder) > 0),
    task_folder TEXT NOT NULL CHECK (length(task_folder) > 0),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
CREATE UNIQUE INDEX folder_layouts_name ON folder_layouts(name) WHERE archived_at IS NULL;
"""
"""The table of the folder layouts."""

_LAYOUT_COLUMNS = ("id", "name", "run_folder", "task_folder", "created_at", "created_by")

FOLDER_LAYOUTS_SEED: list[SeedRow] = [
    (
        "folder_layouts",
        _LAYOUT_COLUMNS,
        tuple(getattr(DEFAULT_FOLDER_LAYOUT, column) for column in _LAYOUT_COLUMNS),
    ),
]
"""The built-in row: the Default folder layout."""


class NewFolderLayout(FrozenModel):
    """A folder layout to add. Raises :class:`ValueError` for templates that break the rules of
    :class:`FolderLayout`."""

    id: RandomId = Field(default_factory=new_id)
    name: str = Field(min_length=1)
    run_folder: str = PathTemplate.RUN_FOLDER
    task_folder: str = "{__task__}"

    @model_validator(mode="after")
    def _check(self) -> Self:
        run = PathTemplate(self.run_folder)
        PathTemplate(self.task_folder)  # any metadata field: a task that leaves a level empty is a Start problem
        if run.depth != 1:
            raise ValueError("run_folder names more than 1 folder")
        if unknown := sorted(run.names - PathTemplate.RUN_VALUES):
            values = ", ".join(f"{{{name}}}" for name in sorted(PathTemplate.RUN_VALUES))
            raise ValueError(f"run_folder: {', '.join(unknown)} are not values of an acquisition: use {values}")
        if PathTemplate.START_TIME not in run.names:
            raise ValueError(f"run_folder needs {{{PathTemplate.START_TIME}}}, so that each acquisition has its own")
        return self


_LAYOUTS = """
SELECT id, name, run_folder, task_folder, created_at, created_by, archived_at FROM folder_layouts
WHERE archived_at IS NULL ORDER BY name COLLATE NOCASE
"""
_LAYOUT_BY_ID = """
SELECT id, name, run_folder, task_folder, created_at, created_by, archived_at FROM folder_layouts WHERE id = ?
"""


class FolderLayoutsReader:
    """The folder layouts of the hub's records in ``database``: the reads."""

    def __init__(self, database: DatabaseReader) -> None:
        self._reader = database

    def listed(self) -> list[FolderLayout]:
        """Every folder layout that is not archived, by name."""
        return self._reader.query(FolderLayout, _LAYOUTS)

    def get(self, layout_id: str) -> FolderLayout | None:
        """The folder layout ``layout_id``, or ``None``."""
        rows = self._reader.query(FolderLayout, _LAYOUT_BY_ID, (layout_id,))
        return rows[0] if rows else None


class FolderLayouts(FolderLayoutsReader):
    """The folder layouts of the hub's records in ``database``: every read, and every change."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._db = database

    def add(self, layout: NewFolderLayout, by: str) -> FolderLayout:
        """Add a folder layout. The same layout sent twice is added 1 time."""
        name = layout.name.strip()
        self._db.execute(
            "INSERT INTO folder_layouts (id, name, run_folder, task_folder, created_at, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
            (layout.id, name, layout.run_folder, layout.task_folder, now(), by),
        )
        found = self._db.query(FolderLayout, _LAYOUT_BY_ID, (layout.id,))[0]
        if (found.name, found.run_folder, found.task_folder) != (name, layout.run_folder, layout.task_folder):
            raise RejectedError(f"The id {layout.id} is taken in folder_layouts.")
        return found


__all__ = ["FOLDER_LAYOUTS_SEED", "FOLDER_LAYOUTS_SQL", "FolderLayouts", "FolderLayoutsReader", "NewFolderLayout"]
