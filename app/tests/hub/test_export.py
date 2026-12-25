"""The setup file: an export imports into another hub as it was, and a second import changes nothing. A preview keeps
nothing, and a file that does not fit changes nothing."""

from pathlib import Path

import pytest
from vxl_app.hub.db import HubDatabase
from vxl_app.hub.export import SECTIONS, HubExport, apply_import, preview_import, read_export
from vxl_app.hub.folder_layouts import NewFolderLayout
from vxl_app.hub.people import NewPerson
from vxl_app.hub.stores import Store
from vxlib.domain.metadata import MetadataSchema
from vxlib.issues import RejectedError

BY = "computer:test"

CLEARING = {
    "title": "Clearing",
    "x-voxel-applies-to": "procedure",
    "type": "object",
    "properties": {"hours": {"type": "number"}},
}


async def _hub(path: Path) -> HubDatabase:
    hub = HubDatabase(path)
    await hub.write(
        hub.stores.set, Store(name="vast", endpoint="http://10.0.0.1", region="aind", roots={"scans": "aind/scans"}), BY
    )
    await hub.write(hub.people.add, NewPerson(name="Ana Lopez", role="manager"), BY)
    await hub.write(hub.metadata_types.import_schema, MetadataSchema(CLEARING), BY)
    await hub.write(
        hub.folder_layouts.add, NewFolderLayout(name="By subject", task_folder="{subject_id}/{__task__}"), BY
    )
    return hub


async def test_an_export_imports_into_another_hub_as_it_was_and_again_changes_nothing(tmp_path: Path) -> None:
    source = await _hub(tmp_path / "a.sqlite3")
    file = HubExport.model_validate_json((await source.read(read_export, source, SECTIONS)).model_dump_json())
    target = HubDatabase(tmp_path / "b.sqlite3")

    first = await target.write(apply_import, target, file, BY)
    again = await target.write(apply_import, target, file, BY)

    assert [(item.section, item.outcome) for item in first] == [(section, "added") for section in SECTIONS]
    assert {item.outcome for item in again} == {"unchanged"}
    assert await target.read(read_export, target, SECTIONS) == file


async def test_a_preview_keeps_nothing(tmp_path: Path) -> None:
    hub = await _hub(tmp_path / "a.sqlite3")
    file = await hub.read(read_export, hub, SECTIONS)
    moved = HubExport(stores=[file.stores[0].model_copy(update={"region": "west"})], people=file.people)

    planned = await hub.write(preview_import, hub, moved, BY)

    assert [(item.name, item.outcome) for item in planned] == [("vast", "changed"), ("Ana Lopez", "unchanged")]
    assert hub.stores.listed()["vast"].region == "aind"


async def test_a_file_that_does_not_fit_changes_nothing(tmp_path: Path) -> None:
    hub = await _hub(tmp_path / "a.sqlite3")
    layout = (
        (await hub.read(read_export, hub, ["folder_layouts"]))
        .folder_layouts[0]
        .model_copy(update={"task_folder": "{__task__}"})
    )

    with pytest.raises(RejectedError, match="never changes"):
        await hub.write(apply_import, hub, HubExport(stores=[Store(name="new")], folder_layouts=[layout]), BY)

    assert "new" not in hub.stores.listed()
