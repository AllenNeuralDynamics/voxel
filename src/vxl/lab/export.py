"""The lab file: what people set up 1 time in a lab, as 1 JSON or YAML file, to keep, to edit, or to give to another
lab. It has sections: stores, people, metadata types, folder layouts and workflows.

- Projects, experiments, specimens and procedures stay out: they grow each day, and a copy of ``records.sqlite3``
  keeps them. Stations and join codes stay out too: their tokens are secrets.
- Built-in rows stay out, because each lab has them: the Default folder layout, and the first version of each
  built-in metadata type.
- :func:`read_export` reads the sections. :func:`apply_import` adds each item that is new and changes each item that
  differs, and never deletes. It finds an item by its key: a store, a folder layout and a workflow by name, a person by
  id, and a metadata type by kind and title. A workflow names its steps by the names of their procedure types."""

import sqlite3
from collections.abc import Collection
from typing import Annotated, Any, Literal, Self, get_args

from pydantic import AfterValidator, Field, JsonValue, model_validator
from vxl_core.errors import RejectedError
from vxl_core.metadata import VOXEL, MetadataSchema
from vxlib.schema import FrozenModel

from vxl.lab import people
from vxl.lab.metadata import import_schema, lab_schemas, procedure_type_names
from vxl.lab.people import NewPerson, PersonChange, PersonId, Role, listed_people
from vxl.lab.procedures import NewWorkflow, add_workflow, listed_workflows
from vxl.lab.projects import NewFolderLayout, add_layout, listed_layouts
from vxl.lab.stores import Store, listed_stores, set_store

type Section = Literal["stores", "people", "metadata_types", "folder_layouts", "workflows"]
"""1 part of the lab file."""

SECTIONS: tuple[Section, ...] = get_args(Section.__value__)
"""Every section, in the order of the file. Workflows come after the metadata types that they name."""


def _metadata_schema(body: dict[str, JsonValue]) -> dict[str, JsonValue]:
    MetadataSchema(body)  # raises ValueError for a body that is no metadata schema
    return body


class ExportedPerson(FrozenModel):
    """A person of the lab file. Their id keeps them the same person in each lab."""

    id: PersonId
    name: str = Field(min_length=1)
    role: Role


class ExportedFolderLayout(FrozenModel):
    """A folder layout of the lab file. Its templates follow the rules of
    :class:`~vxl.lab.projects.NewFolderLayout`."""

    name: str = Field(min_length=1)
    run_folder: str
    task_folder: str

    @model_validator(mode="after")
    def _check(self) -> Self:
        NewFolderLayout(name=self.name, run_folder=self.run_folder, task_folder=self.task_folder)
        return self


class ExportedWorkflow(FrozenModel):
    """A workflow of the lab file: the names of the procedure types of its steps, in order."""

    name: str = Field(min_length=1)
    steps: list[str] = Field(min_length=1)


class LabExport(FrozenModel):
    """The lab file. Each section is a list; a section that a file leaves out adds nothing."""

    schema_version: Literal[1] = 1
    stores: list[Store] = Field(default_factory=list)
    people: list[ExportedPerson] = Field(default_factory=list)
    metadata_types: list[Annotated[dict[str, JsonValue], AfterValidator(_metadata_schema)]] = Field(
        default_factory=list, description="The JSON Schema of each type: its title names the type."
    )
    folder_layouts: list[ExportedFolderLayout] = Field(default_factory=list)
    workflows: list[ExportedWorkflow] = Field(default_factory=list)


type Outcome = Literal["added", "changed", "unchanged"]
"""What an import did with 1 item."""


class ImportedItem(FrozenModel):
    """What an import did with 1 item of the lab file."""

    section: Section
    name: str
    outcome: Outcome


def read_export(connection: sqlite3.Connection, sections: Collection[Section]) -> LabExport:
    """The lab file of the records, with the items of ``sections``. The other sections are empty."""
    found: dict[str, Any] = {}
    if "stores" in sections:
        found["stores"] = list(listed_stores(connection).values())
    if "people" in sections:
        found["people"] = [
            ExportedPerson(id=person.id, name=person.name, role=person.role)
            for person in listed_people(connection)
            if person.left_at is None and person.merged_into is None
        ]
    if "metadata_types" in sections:
        found["metadata_types"] = [schema.body for schema in lab_schemas(connection)]
    if "folder_layouts" in sections:
        found["folder_layouts"] = [
            ExportedFolderLayout(name=layout.name, run_folder=layout.run_folder, task_folder=layout.task_folder)
            for layout in listed_layouts(connection)
            if layout.created_by != VOXEL
        ]
    if "workflows" in sections:
        names = procedure_type_names(connection)
        found["workflows"] = [
            ExportedWorkflow(name=workflow.name, steps=[names[step] for step in workflow.steps])
            for workflow in listed_workflows(connection)
        ]
    return LabExport.model_validate(found)


def apply_import(connection: sqlite3.Connection, file: LabExport, by: str) -> list[ImportedItem]:
    """Add each item of ``file`` that is new, and change each item that differs, in the order of :data:`SECTIONS`.
    Give back what it did with each item. Raises :class:`RejectedError` for an item that does not fit the records."""
    done = [
        ImportedItem(section="stores", name=store.name, outcome=_store(connection, store, by)) for store in file.stores
    ]
    done += [
        ImportedItem(section="people", name=person.name, outcome=_person(connection, person, by))
        for person in file.people
    ]
    for body in file.metadata_types:
        schema = MetadataSchema(body)
        kind, added = import_schema(connection, schema, by)
        outcome: Outcome = "unchanged" if not added else "added" if kind.version == 1 else "changed"
        done.append(ImportedItem(section="metadata_types", name=schema.title, outcome=outcome))
    done += [
        ImportedItem(section="folder_layouts", name=layout.name, outcome=_layout(connection, layout, by))
        for layout in file.folder_layouts
    ]
    done += [
        ImportedItem(section="workflows", name=workflow.name, outcome=_workflow(connection, workflow, by))
        for workflow in file.workflows
    ]
    return done


def _store(connection: sqlite3.Connection, store: Store, by: str) -> Outcome:
    before = listed_stores(connection).get(store.name)
    if before == store:
        return "unchanged"
    set_store(connection, store, by)
    return "added" if before is None else "changed"


def _person(connection: sqlite3.Connection, person: ExportedPerson, by: str) -> Outcome:
    before = people.found(connection, person.id)
    if before is None:
        people.add(connection, NewPerson(id=person.id, name=person.name, role=person.role), by)
        return "added"
    if (before.name, before.role) == (person.name.strip(), person.role):
        return "unchanged"
    people.change(connection, person.id, PersonChange(name=person.name, role=person.role))
    return "changed"


def _layout(connection: sqlite3.Connection, layout: ExportedFolderLayout, by: str) -> Outcome:
    name = layout.name.strip()
    before = next((found for found in listed_layouts(connection) if found.name == name), None)
    if before is None:
        new = NewFolderLayout(name=name, run_folder=layout.run_folder, task_folder=layout.task_folder)
        add_layout(connection, new, by)
        return "added"
    if (before.run_folder, before.task_folder) != (layout.run_folder, layout.task_folder):
        raise RejectedError(
            f"The lab has another folder layout named {name}: a layout never changes, so give it a new name."
        )
    return "unchanged"


def _workflow(connection: sqlite3.Connection, workflow: ExportedWorkflow, by: str) -> Outcome:
    ids = {name: type_id for type_id, name in procedure_type_names(connection).items()}
    if missing := [step for step in workflow.steps if step not in ids]:
        raise RejectedError(
            f"The workflow {workflow.name} has steps of types that the lab does not have: {', '.join(missing)}."
        )
    name = workflow.name.strip()
    before = next((found for found in listed_workflows(connection) if found.name == name), None)
    after = add_workflow(connection, NewWorkflow(name=name, steps=[ids[step] for step in workflow.steps]), by)
    return "added" if before is None else "unchanged" if after.version == before.version else "changed"


__all__ = [
    "SECTIONS",
    "ExportedFolderLayout",
    "ExportedPerson",
    "ExportedWorkflow",
    "ImportedItem",
    "LabExport",
    "Outcome",
    "Section",
    "apply_import",
    "read_export",
]
