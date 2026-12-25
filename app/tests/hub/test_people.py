"""The people of the Hub: a merge points every merged name to 1 person, and an unmerge undoes it."""

from pathlib import Path

import pytest
from vxl_app.hub.db import HubDatabase
from vxl_app.hub.people import NewPerson, Person, PersonChange
from vxlib.issues import RejectedError

BY = "computer:test"


def _get(hub: HubDatabase, person_id: str) -> Person:
    found = hub.people.get(person_id)
    assert found is not None
    return found


async def test_a_merge_points_to_1_person_and_an_unmerge_undoes_it(tmp_path: Path) -> None:
    hub = HubDatabase(tmp_path / "hub.sqlite3")
    ana, anna, lopez = [
        await hub.write(hub.people.add, NewPerson(name=name), BY) for name in ("Ana", "Anna", "Ana Lopez")
    ]

    await hub.write(hub.people.merge, anna.id, ana.id, BY)
    await hub.write(hub.people.merge, ana.id, lopez.id, BY)  # Anna, merged into Ana before, now points to Ana Lopez too
    with pytest.raises(RejectedError, match="merged into"):
        await hub.write(hub.people.merge, lopez.id, ana.id, BY)
    merged = {person.name: person.merged_into for person in hub.people.listed()}
    await hub.write(hub.people.unmerge, ana.id)
    await hub.write(hub.people.change, lopez.id, PersonChange(role="manager", left=True))

    assert merged == {"Ana": lopez.id, "Anna": lopez.id, "Ana Lopez": None}
    assert _get(hub, ana.id).merged_into is None
    assert _get(hub, anna.id).merged_into == lopez.id
    assert _get(hub, lopez.id).left_at is not None
