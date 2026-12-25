"""The setup file of a hub: what people set up 1 time in a hub, as 1 JSON or YAML file, to keep, to edit, or to give
to another hub. It has sections: stores, people, metadata types, folder layouts.

- Samples and procedures stay out: they grow each day, and a copy of ``records.sqlite3``
  keeps them. Stations and join codes stay out too: their tokens are secrets.
- Built-in rows stay out, because each hub has them: the Default folder layout, and the first version of each
  built-in metadata type.
- :func:`read_export` reads the sections. :func:`apply_import` adds each item that is new and changes each item that
  differs, and never deletes; :func:`preview_import` says what it would do. Run them through
  :meth:`~vxl_app.hub.db.HubDatabase.read` and :meth:`~vxl_app.hub.db.HubDatabase.write`. An import
  finds an item by its key: a store, a folder layout by name, a person by id, and a metadata type by
  kind and title."""

from collections.abc import Collection
from typing import Annotated, Any, Literal, NoReturn, Self, get_args

from pydantic import AfterValidator, Field, JsonValue, model_validator
from vxlib.domain import VOXEL
from vxlib.domain.metadata import MetadataSchema
from vxlib.issues import RejectedError
from vxlib.schema import FrozenModel

from vxl_app.hub.db import HubDatabase, HubReader
from vxl_app.hub.folder_layouts import NewFolderLayout
from vxl_app.hub.people import NewPerson, PersonChange, PersonId, Role
from vxl_app.hub.stores import Store

type Section = Literal["stores", "people", "metadata_types", "folder_layouts"]
"""1 part of the setup file."""

SECTIONS: tuple[Section, ...] = get_args(Section.__value__)
"""Every section, in the order of the file. Workflows come after the metadata types that they name."""


def _metadata_schema(body: dict[str, JsonValue]) -> dict[str, JsonValue]:
    MetadataSchema(body)  # raises ValueError for a body that is no metadata schema
    return body


class ExportedPerson(FrozenModel):
    """A person of the setup file. Their id keeps them the same person in each hub."""

    id: PersonId
    name: str = Field(min_length=1)
    role: Role


class ExportedFolderLayout(FrozenModel):
    """A folder layout of the setup file. Its templates follow the rules of
    :class:`~vxl_app.hub.folder_layouts.NewFolderLayout`."""

    name: str = Field(min_length=1)
    run_folder: str
    task_folder: str

    @model_validator(mode="after")
    def _check(self) -> Self:
        NewFolderLayout(name=self.name, run_folder=self.run_folder, task_folder=self.task_folder)
        return self


class HubExport(FrozenModel):
    """The setup file. Each section is a list; a section that a file leaves out adds nothing."""

    schema_version: Literal[1] = 1
    stores: list[Store] = Field(default_factory=list)
    people: list[ExportedPerson] = Field(default_factory=list)
    metadata_types: list[Annotated[dict[str, JsonValue], AfterValidator(_metadata_schema)]] = Field(
        default_factory=list, description="The JSON Schema of each type: its title names the type."
    )
    folder_layouts: list[ExportedFolderLayout] = Field(default_factory=list)


type Outcome = Literal["added", "changed", "unchanged"]
"""What an import did with 1 item."""


class ImportedItem(FrozenModel):
    """What an import did with 1 item of the setup file."""

    section: Section
    name: str
    outcome: Outcome


def read_export(hub: HubReader, sections: Collection[Section]) -> HubExport:
    """The setup file of the records, with the items of ``sections``. The other sections are empty."""
    found: dict[str, Any] = {}
    if "stores" in sections:
        found["stores"] = list(hub.stores.listed().values())
    if "people" in sections:
        found["people"] = [
            ExportedPerson(id=person.id, name=person.name, role=person.role)
            for person in hub.people.listed()
            if person.left_at is None and person.merged_into is None
        ]
    if "metadata_types" in sections:
        found["metadata_types"] = [schema.body for schema in hub.metadata_types.custom_schemas()]
    if "folder_layouts" in sections:
        found["folder_layouts"] = [
            ExportedFolderLayout(name=layout.name, run_folder=layout.run_folder, task_folder=layout.task_folder)
            for layout in hub.folder_layouts.listed()
            if layout.created_by != VOXEL
        ]
    return HubExport.model_validate(found)


def apply_import(hub: HubDatabase, file: HubExport, by: str) -> list[ImportedItem]:
    """Add each item of ``file`` that is new, and change each item that differs, in the order of :data:`SECTIONS`.
    Give back what it did with each item. Raises :class:`RejectedError` for an item that does not fit the records."""
    done = [ImportedItem(section="stores", name=store.name, outcome=_store(hub, store, by)) for store in file.stores]
    done += [
        ImportedItem(section="people", name=person.name, outcome=_person(hub, person, by)) for person in file.people
    ]
    for body in file.metadata_types:
        schema = MetadataSchema(body)
        kind, added = hub.metadata_types.import_schema(schema, by)
        outcome: Outcome = "unchanged" if not added else "added" if kind.version == 1 else "changed"
        done.append(ImportedItem(section="metadata_types", name=schema.title, outcome=outcome))
    done += [
        ImportedItem(section="folder_layouts", name=layout.name, outcome=_layout(hub, layout, by))
        for layout in file.folder_layouts
    ]
    return done


def preview_import(hub: HubDatabase, file: HubExport, by: str) -> list[ImportedItem]:
    """What :func:`apply_import` would do with ``file``. It changes nothing."""

    def undone() -> NoReturn:
        with hub.database.transaction():  # a part of the change, which the error undoes
            raise _UndoError(apply_import(hub, file, by))

    try:
        undone()
    except _UndoError as undo:
        return undo.done


class _UndoError(Exception):
    """Undoes the change of a preview, and carries what the change did."""

    def __init__(self, done: list[ImportedItem]) -> None:
        self.done = done


def _store(hub: HubDatabase, store: Store, by: str) -> Outcome:
    before = hub.stores.listed().get(store.name)
    if before == store:
        return "unchanged"
    hub.stores.set(store, by)
    return "added" if before is None else "changed"


def _person(hub: HubDatabase, person: ExportedPerson, by: str) -> Outcome:
    before = hub.people.get(person.id)
    if before is None:
        hub.people.add(NewPerson(id=person.id, name=person.name, role=person.role), by)
        return "added"
    if (before.name, before.role) == (person.name.strip(), person.role):
        return "unchanged"
    hub.people.change(person.id, PersonChange(name=person.name, role=person.role))
    return "changed"


def _layout(hub: HubDatabase, layout: ExportedFolderLayout, by: str) -> Outcome:
    name = layout.name.strip()
    before = next((found for found in hub.folder_layouts.listed() if found.name == name), None)
    if before is None:
        hub.folder_layouts.add(
            NewFolderLayout(name=name, run_folder=layout.run_folder, task_folder=layout.task_folder), by
        )
        return "added"
    if (before.run_folder, before.task_folder) != (layout.run_folder, layout.task_folder):
        raise RejectedError(
            f"The hub has another folder layout named {name}: a layout never changes, so give it a new name."
        )
    return "unchanged"


__all__ = [
    "SECTIONS",
    "ExportedFolderLayout",
    "ExportedPerson",
    "HubExport",
    "ImportedItem",
    "Outcome",
    "Section",
    "apply_import",
    "preview_import",
    "read_export",
]
