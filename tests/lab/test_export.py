"""The lab file: an export imports into another lab as it was, and a second import changes nothing. A preview keeps
nothing, and a file that does not fit changes nothing."""

from pathlib import Path

import pytest
from vxl_core.errors import RejectedError
from vxl_core.metadata import IMAGING_TYPE_ID, MetadataSchema

from vxl.lab import LabRecords, NewFolderLayout, NewPerson, NewWorkflow, Store
from vxl.lab.export import SECTIONS, LabExport

BY = "computer:test"

CLEARING = {
    "title": "Clearing",
    "x-voxel-applies-to": "procedure",
    "type": "object",
    "properties": {"hours": {"type": "number"}},
}


async def _lab(path: Path) -> LabRecords:
    """A lab with 1 item in each section: its workflow names a type of its own and a built-in type."""
    lab = LabRecords(path)
    await lab.set_store(
        Store(name="vast", endpoint="http://10.0.0.1", region="aind", roots={"scans": "aind/scans"}), BY
    )
    await lab.add_person(NewPerson(name="Ana Lopez", role="manager"), BY)
    clearing, _ = await lab.import_schema(MetadataSchema(CLEARING), BY)
    await lab.add_folder_layout(NewFolderLayout(name="By subject", task_folder="{subject_id}/{__task__}"), BY)
    await lab.add_workflow(NewWorkflow(name="Clear, then image", steps=[clearing.id, IMAGING_TYPE_ID]), BY)
    return lab


async def test_an_export_imports_into_another_lab_as_it_was_and_again_changes_nothing(tmp_path: Path) -> None:
    source = await _lab(tmp_path / "a.sqlite3")
    file = LabExport.model_validate_json(source.export(SECTIONS).model_dump_json())
    target = LabRecords(tmp_path / "b.sqlite3")

    first = await target.import_file(file, BY)
    again = await target.import_file(file, BY)

    assert [(item.section, item.outcome) for item in first] == [(section, "added") for section in SECTIONS]
    assert {item.outcome for item in again} == {"unchanged"}
    assert target.export(SECTIONS) == file
    assert file.workflows[0].steps == ["Clearing", "Imaging"]


async def test_a_preview_keeps_nothing(tmp_path: Path) -> None:
    lab = await _lab(tmp_path / "a.sqlite3")
    file = lab.export(SECTIONS)
    moved = LabExport(stores=[file.stores[0].model_copy(update={"region": "west"})], people=file.people)

    planned = await lab.preview_import(moved, BY)

    assert [(item.name, item.outcome) for item in planned] == [("vast", "changed"), ("Ana Lopez", "unchanged")]
    assert lab.stores.listed()["vast"].region == "aind"


async def test_a_file_that_does_not_fit_changes_nothing(tmp_path: Path) -> None:
    lab = await _lab(tmp_path / "a.sqlite3")
    layout = lab.export(["folder_layouts"]).folder_layouts[0].model_copy(update={"task_folder": "{__task__}"})

    with pytest.raises(RejectedError, match="never changes"):
        await lab.import_file(LabExport(stores=[Store(name="new")], folder_layouts=[layout]), BY)

    assert "new" not in lab.stores.listed()
