"""Projects, their experiments, the specimens of each experiment, and the folder layouts that projects use. A
project holds the experiments of 1 scientific question; an experiment (a study, such as 1 cohort) holds specimens; a
specimen (a mouse, a brain, a slab) may come from parent specimens. Every acquisition picks 1 experiment, and names
its folders by the folder layout of the experiment's project."""

import sqlite3
from typing import Any, Self

from pydantic import Field, model_validator
from vxl_core.errors import NotFoundError, RejectedError
from vxl_core.files import Database
from vxl_core.metadata import GENERAL_ID, VOXEL
from vxl_core.storage import DEFAULT_FOLDER_LAYOUT, DEFAULT_LAYOUT_ID, FolderLayout, PathTemplate
from vxlib.schema import FrozenModel, RandomId, new_id

from vxl.lab import _typed
from vxl.lab._typed import TYPE_KEYS, TypedRow, history_table, typed_columns
from vxl.lab.metadata import EXPERIMENT_TYPE_ID, PROJECT_TYPE_ID, SPECIMEN_TYPE_ID
from vxl.replication import next_change, now

_PROJECT_COLUMNS = """
    name TEXT NOT NULL,
    folder_layout_id TEXT NOT NULL,""" + typed_columns("project")
_EXPERIMENT_COLUMNS = """
    project_id TEXT NOT NULL,
    name TEXT NOT NULL,""" + typed_columns("experiment")
_SPECIMEN_COLUMNS = """
    experiment_id TEXT NOT NULL,
    name TEXT NOT NULL,""" + typed_columns("specimen")

PROJECTS_SQL = f"""
-- Folder layouts: how a project's acquisitions name their folders.
CREATE TABLE folder_layouts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(name) > 0),
    run_folder TEXT NOT NULL CHECK (length(run_folder) > 0),
    task_folder TEXT NOT NULL CHECK (length(task_folder) > 0),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE
) STRICT;
CREATE UNIQUE INDEX folder_layouts_name ON folder_layouts(name) WHERE archived_at IS NULL;

-- Projects, their experiments, and the specimens of each experiment.
CREATE TABLE projects (
    id TEXT PRIMARY KEY,{_PROJECT_COLUMNS},
    FOREIGN KEY (folder_layout_id) REFERENCES folder_layouts(id),{TYPE_KEYS}
) STRICT;
CREATE UNIQUE INDEX projects_name ON projects(name) WHERE archived_at IS NULL;
{history_table("projects", _PROJECT_COLUMNS)}
CREATE TABLE experiments (
    id TEXT PRIMARY KEY,{_EXPERIMENT_COLUMNS},
    FOREIGN KEY (project_id) REFERENCES projects(id),{TYPE_KEYS}
) STRICT;
CREATE UNIQUE INDEX experiments_name ON experiments(project_id, name) WHERE archived_at IS NULL;
{history_table("experiments", _EXPERIMENT_COLUMNS)}
CREATE TABLE specimens (
    id TEXT PRIMARY KEY,{_SPECIMEN_COLUMNS},
    FOREIGN KEY (experiment_id) REFERENCES experiments(id),{TYPE_KEYS}
) STRICT;
CREATE UNIQUE INDEX specimens_name ON specimens(name) WHERE archived_at IS NULL;
CREATE INDEX specimens_experiment ON specimens(experiment_id) WHERE archived_at IS NULL;
{history_table("specimens", _SPECIMEN_COLUMNS)}
CREATE TABLE specimen_parents (
    specimen_id TEXT NOT NULL REFERENCES specimens(id),
    parent_id TEXT NOT NULL REFERENCES specimens(id),
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (specimen_id, parent_id),
    CHECK (specimen_id <> parent_id)
) STRICT;
"""
"""The tables of folder layouts, projects, experiments and specimens."""

_TYPED_VALUES = (1, "{}", 1, 0, VOXEL, 0, VOXEL)
_TYPED_COLUMNS = ("type_version", "metadata", "revision", "created_at", "created_by", "updated_at", "updated_by")


_LAYOUT_COLUMNS = ("id", "name", "run_folder", "task_folder", "created_at", "created_by")

PROJECTS_SEED: list[tuple[str, tuple[str, ...], tuple[Any, ...]]] = [
    (
        "folder_layouts",
        _LAYOUT_COLUMNS,
        tuple(getattr(DEFAULT_FOLDER_LAYOUT, column) for column in _LAYOUT_COLUMNS),
    ),
    (
        "projects",
        ("id", "name", "folder_layout_id", "type_id", *_TYPED_COLUMNS),
        (GENERAL_ID, "General", DEFAULT_LAYOUT_ID, PROJECT_TYPE_ID, *_TYPED_VALUES),
    ),
    (
        "experiments",
        ("id", "project_id", "name", "type_id", *_TYPED_COLUMNS),
        (GENERAL_ID, GENERAL_ID, "General", EXPERIMENT_TYPE_ID, *_TYPED_VALUES),
    ),
]
"""The built-in rows: the Default folder layout, and the General project with its General experiment. Each is a
table, its columns and their values."""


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


class Project(TypedRow):
    """1 project."""

    name: str
    folder_layout_id: str


class NewProject(FrozenModel):
    """A project to add."""

    id: RandomId = Field(default_factory=new_id)
    name: str = Field(min_length=1)
    folder_layout_id: str = DEFAULT_LAYOUT_ID
    type_id: str = PROJECT_TYPE_ID
    metadata: dict[str, Any] = Field(default_factory=dict)


class Experiment(TypedRow):
    """1 experiment of a project."""

    project_id: str
    name: str


class NewExperiment(FrozenModel):
    """An experiment to add."""

    id: RandomId = Field(default_factory=new_id)
    project_id: str
    name: str = Field(min_length=1)
    type_id: str = EXPERIMENT_TYPE_ID
    metadata: dict[str, Any] = Field(default_factory=dict)


class Specimen(TypedRow):
    """1 specimen of an experiment, and the specimens it came from."""

    experiment_id: str
    name: str
    parents: list[str]


class NewSpecimen(FrozenModel):
    """A specimen to add. ``id`` is made by the caller, so that a station can name it before the lab has it."""

    id: RandomId = Field(default_factory=new_id)
    experiment_id: str
    name: str = Field(min_length=1)
    type_id: str = SPECIMEN_TYPE_ID
    metadata: dict[str, Any] = Field(default_factory=dict)
    parents: list[str] = Field(default_factory=list)


_LAYOUTS = """
SELECT id, name, run_folder, task_folder, created_at, created_by, archived_at FROM folder_layouts
WHERE archived_at IS NULL ORDER BY name COLLATE NOCASE
"""
_LAYOUT_BY_ID = """
SELECT id, name, run_folder, task_folder, created_at, created_by, archived_at FROM folder_layouts WHERE id = ?
"""
_LAYOUT_OF_EXPERIMENT = """
SELECT l.id, l.name, l.run_folder, l.task_folder, l.created_at, l.created_by, l.archived_at
FROM experiments AS e JOIN projects AS p ON p.id = e.project_id JOIN folder_layouts AS l ON l.id = p.folder_layout_id
WHERE e.id = ?
"""


class FolderLayouts:
    """The folder layouts of the lab's records in ``database``: reads only."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def listed(self) -> list[FolderLayout]:
        """Every folder layout that is not archived, by name."""
        with self._database.transaction() as connection:
            return listed_layouts(connection)

    def of_experiment(self, experiment_id: str) -> FolderLayout | None:
        """The folder layout of the project of the experiment ``experiment_id``; ``None`` for an unknown one."""
        with self._database.transaction() as connection:
            row = connection.execute(
                _LAYOUT_OF_EXPERIMENT,
                (experiment_id,),
            ).fetchone()
        return None if row is None else FolderLayout.model_validate(dict(row))


def listed_layouts(connection: sqlite3.Connection) -> list[FolderLayout]:
    """Every folder layout that is not archived, by name."""
    return [FolderLayout.model_validate(dict(row)) for row in connection.execute(_LAYOUTS).fetchall()]


class Projects:
    """The projects of the lab's records in ``database``: reads only."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def listed(self) -> list[Project]:
        """Every project that is not archived, by name."""
        return [Project.model_validate(row) for row in _listed(self._database, "projects", "")]

    def get(self, project_id: str) -> Project | None:
        """The project ``project_id``, or ``None``."""
        with self._database.transaction() as connection:
            row = _typed.row_of(connection, "projects", project_id)
        return None if row is None else Project.model_validate(row)


class Experiments:
    """The experiments of the lab's records in ``database``: reads only."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def listed(self) -> list[Experiment]:
        """Every experiment that is not archived, of a project that is not archived, by project and name."""
        rows = _listed(
            self._database,
            "experiments",
            "AND project_id IN (SELECT id FROM projects WHERE archived_at IS NULL)",
            order="project_id, name COLLATE NOCASE",
        )
        return [Experiment.model_validate(row) for row in rows]

    def get(self, experiment_id: str) -> Experiment | None:
        """The experiment ``experiment_id``, or ``None``."""
        with self._database.transaction() as connection:
            row = _typed.row_of(connection, "experiments", experiment_id)
        return None if row is None else Experiment.model_validate(row)


class Specimens:
    """The specimens of the lab's records in ``database``: reads only."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def of_experiment(self, experiment_id: str) -> list[Specimen]:
        """The specimens of the experiment ``experiment_id`` that are not archived, by name."""
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT id FROM specimens WHERE experiment_id = ? AND archived_at IS NULL ORDER BY name COLLATE NOCASE",
                (experiment_id,),
            ).fetchall()
            return [_specimen(connection, row[0]) for row in rows]

    def get(self, specimen_id: str) -> Specimen | None:
        """The specimen ``specimen_id``, or ``None``."""
        with self._database.transaction() as connection:
            return (
                None
                if _typed.row_of(connection, "specimens", specimen_id) is None
                else _specimen(connection, specimen_id)
            )


def add_layout(connection: sqlite3.Connection, layout: NewFolderLayout, by: str) -> FolderLayout:
    """Add a folder layout. The same layout sent twice is added 1 time."""
    connection.execute(
        "INSERT INTO folder_layouts (id, name, run_folder, task_folder, created_at, created_by, change_seq) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
        (layout.id, layout.name.strip(), layout.run_folder, layout.task_folder, now(), by, next_change(connection)),
    )
    row = connection.execute(
        _LAYOUT_BY_ID,
        (layout.id,),
    ).fetchone()
    found = FolderLayout.model_validate(dict(row))
    if (found.name, found.run_folder, found.task_folder) != (
        layout.name.strip(),
        layout.run_folder,
        layout.task_folder,
    ):
        raise RejectedError(f"The id {layout.id} is taken in folder_layouts.")
    return found


def add_project(connection: sqlite3.Connection, project: NewProject, by: str) -> Project:
    """Add a project, with its metadata checked by the newest version of its type."""
    _exists(connection, "folder_layouts", project.folder_layout_id, "folder layout")
    own = {"name": project.name.strip(), "folder_layout_id": project.folder_layout_id}
    row = _typed.insert(connection, "projects", "project", project.id, own, project.type_id, project.metadata, by)
    return Project.model_validate(row)


def add_experiment(connection: sqlite3.Connection, experiment: NewExperiment, by: str) -> Experiment:
    """Add an experiment to a project, with its metadata checked by the newest version of its type."""
    _exists(connection, "projects", experiment.project_id, "project")
    own = {"project_id": experiment.project_id, "name": experiment.name.strip()}
    row = _typed.insert(
        connection, "experiments", "experiment", experiment.id, own, experiment.type_id, experiment.metadata, by
    )
    return Experiment.model_validate(row)


def add_specimen(connection: sqlite3.Connection, specimen: NewSpecimen, by: str) -> Specimen:
    """Add a specimen to an experiment, with the specimens it came from, and its metadata checked by the newest
    version of its type."""
    _exists(connection, "experiments", specimen.experiment_id, "experiment")
    for parent in specimen.parents:
        _exists(connection, "specimens", parent, "specimen")
    own = {"experiment_id": specimen.experiment_id, "name": specimen.name.strip()}
    _typed.insert(connection, "specimens", "specimen", specimen.id, own, specimen.type_id, specimen.metadata, by)
    for parent in specimen.parents:
        connection.execute(
            "INSERT INTO specimen_parents (specimen_id, parent_id, created_at, created_by, change_seq) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (specimen.id, parent, now(), by, next_change(connection)),
        )
    return _specimen(connection, specimen.id)


def change_row(
    connection: sqlite3.Connection, table: str, row_id: str, change: _typed.TypedRowChange, by: str
) -> dict[str, Any]:
    """Change the name or the metadata of a project, an experiment or a specimen."""
    return _typed.changed(connection, table, row_id, change, by)


def _specimen(connection: sqlite3.Connection, specimen_id: str) -> Specimen:
    row = _typed.row_of(connection, "specimens", specimen_id)
    if row is None:
        raise NotFoundError(f"No specimen {specimen_id}.")
    parents = connection.execute(
        "SELECT parent_id FROM specimen_parents WHERE specimen_id = ? ORDER BY parent_id", (specimen_id,)
    ).fetchall()
    return Specimen.model_validate({**row, "parents": [parent[0] for parent in parents]})


def _listed(database: Database, table: str, where: str, *, order: str = "name COLLATE NOCASE") -> list[dict[str, Any]]:
    with database.transaction() as connection:
        # SQL text: table names and clauses come from this module only
        rows = connection.execute(
            f"SELECT id FROM {table} WHERE archived_at IS NULL {where} ORDER BY {order}"  # noqa: S608
        ).fetchall()
        found = [_typed.row_of(connection, table, row[0]) for row in rows]
    return [row for row in found if row is not None]


def _exists(connection: sqlite3.Connection, table: str, row_id: str, what: str) -> None:
    # SQL text: table names come from this module only
    if connection.execute(f"SELECT 1 FROM {table} WHERE id = ? AND archived_at IS NULL", (row_id,)).fetchone() is None:  # noqa: S608
        raise NotFoundError(f"No {what} {row_id}.")


__all__ = [
    "PROJECTS_SEED",
    "PROJECTS_SQL",
    "Experiment",
    "Experiments",
    "FolderLayouts",
    "NewExperiment",
    "NewFolderLayout",
    "NewProject",
    "NewSpecimen",
    "Project",
    "Projects",
    "Specimen",
    "Specimens",
]
