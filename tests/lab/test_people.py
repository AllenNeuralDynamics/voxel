"""The lab's people: a merge points every merged name to 1 person, and an unmerge undoes it."""

from pathlib import Path

import pytest
from vxl_core.errors import RejectedError

from vxl.lab import LabRecords, NewPerson, Person, PersonChange

BY = "computer:test"


def _get(lab: LabRecords, person_id: str) -> Person:
    found = lab.people.get(person_id)
    assert found is not None
    return found


async def test_a_merge_points_to_1_person_and_an_unmerge_undoes_it(tmp_path: Path) -> None:
    lab = LabRecords(tmp_path / "lab.sqlite3")
    ana, anna, lopez = [await lab.add_person(NewPerson(name=name), BY) for name in ("Ana", "Anna", "Ana Lopez")]

    await lab.merge_person(anna.id, ana.id, BY)
    await lab.merge_person(ana.id, lopez.id, BY)  # Anna, merged into Ana before, now points to Ana Lopez too
    with pytest.raises(RejectedError, match="merged into"):
        await lab.merge_person(lopez.id, ana.id, BY)
    merged = {person.name: person.merged_into for person in lab.people.listed()}
    await lab.unmerge_person(ana.id)
    await lab.change_person(lopez.id, PersonChange(role="manager", left=True))

    assert merged == {"Ana": lopez.id, "Anna": lopez.id, "Ana Lopez": None}
    assert _get(lab, ana.id).merged_into is None
    assert _get(lab, anna.id).merged_into == lopez.id
    assert _get(lab, lopez.id).left_at is not None
