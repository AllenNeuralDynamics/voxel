"""The people of a lab: who they are, their role, who left, and which names were merged. They live in the hub's
records only; a station reads its replica of them, and adds a person through its outbox.

Nothing is deleted. A person who left keeps a ``left_at``; a merge keeps 1 row per merged person, and an unmerge sets
``unmerged_at``. Records keep the operator id of the time, and a read follows the merge to the person now."""

from typing import Literal

from pydantic import Field
from vxlib.issues import NotFoundError, RejectedError
from vxlib.schema import FrozenModel, RandomId, new_id
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import now

PEOPLE_SQL = """
CREATE TABLE people (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(name) > 0),
    role TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    left_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
CREATE TABLE person_merges (
    person_id TEXT PRIMARY KEY REFERENCES people(id),
    into_id TEXT NOT NULL REFERENCES people(id),
    merged_at INTEGER NOT NULL,
    merged_by TEXT NOT NULL,
    unmerged_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
"""
"""The tables of people, and of the merges of 2 rows that are 1 person."""


PersonId = RandomId
"""The id of a person: random, never reused. A station makes it for a person whom it adds."""

type Role = Literal["admin", "manager", "operator", "viewer", "client"]
"""What a person may do in the hub. Kept now, checked once people log in."""


class Person(FrozenModel):
    """1 person as a window reads them. ``merged_into`` is the person they are now, after a merge."""

    id: PersonId
    name: str = Field(min_length=1)
    role: Role
    created_at: int
    created_by: str
    left_at: int | None
    merged_into: PersonId | None


class NewPerson(FrozenModel):
    """A person to add. ``id`` is made when it is read, so that a station names them before the hub has them, and
    the hub adds them 1 time when the same request comes again."""

    id: PersonId = Field(default_factory=new_id)
    name: str = Field(min_length=1)
    role: Role = "operator"


class PersonChange(FrozenModel):
    """What a change to a person sets: each field that is given."""

    name: str | None = Field(default=None, min_length=1)
    role: Role | None = None
    left: bool | None = None


_LISTED = """
SELECT p.id, p.name, p.role, p.created_at, p.created_by, p.left_at, m.into_id AS merged_into
FROM people AS p LEFT JOIN person_merges AS m ON m.person_id = p.id AND m.unmerged_at IS NULL
"""


class PeopleReader:
    """The people of the hub's records in ``database``: the reads."""

    def __init__(self, database: DatabaseReader) -> None:
        self._reader = database

    def listed(self) -> list[Person]:
        """Every person, by name."""
        return self._reader.query(Person, f"{_LISTED} ORDER BY p.name COLLATE NOCASE, p.id")

    def get(self, person_id: str) -> Person | None:
        """The person ``person_id``, or ``None``."""
        rows = self._reader.query(Person, f"{_LISTED} WHERE p.id = ?", (person_id,))
        return rows[0] if rows else None

    def _existing(self, person_id: str) -> Person:
        if (person := self.get(person_id)) is None:
            raise NotFoundError(f"No person {person_id}.")
        return person

    def _merged_into(self, person_id: str) -> str | None:
        sql = "SELECT into_id FROM person_merges WHERE person_id = ? AND unmerged_at IS NULL"
        rows = self._reader.query(dict[str, str], sql, (person_id,))
        return rows[0]["into_id"] if rows else None


class People(PeopleReader):
    """The people of the hub's records in ``database``: every read, and every change."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._db = database

    def add(self, person: NewPerson, by: str) -> Person:
        """Add ``person``. A person with that id stays as they are, so that a request sent twice adds them 1 time. 2
        people may have the same name: a merge makes them 1."""
        self._db.execute(
            "INSERT INTO people (id, name, role, created_at, created_by) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO NOTHING",
            (person.id, person.name.strip(), person.role, now(), by),
        )
        return self._existing(person.id)

    def change(self, person_id: str, change: PersonChange) -> Person:
        """Rename a person, give them another role, or mark that they left or came back."""
        person = self._existing(person_id)
        left_at = person.left_at if change.left is None else (person.left_at or now()) if change.left else None
        name, role = (change.name or person.name).strip(), change.role or person.role
        self._db.execute(
            "UPDATE people SET name = ?, role = ?, left_at = ? WHERE id = ?", (name, role, left_at, person_id)
        )
        return self._existing(person_id)

    def merge(self, person_id: str, into: str, by: str) -> Person:
        """Make ``person_id`` the same person as ``into``. People merged into ``person_id`` before now point to
        ``into`` too. Raises :class:`NotFoundError` for an unknown person, and :class:`RejectedError` for a merge into
        oneself or into a merged person."""
        for known in (person_id, into):
            self._existing(known)
        if person_id == into:
            raise RejectedError("A person cannot be merged into themself.")
        if self._merged_into(into) is not None:
            raise RejectedError("Merge into the person they were merged into.")
        at = now()
        sql = "SELECT person_id FROM person_merges WHERE into_id = ? AND unmerged_at IS NULL"
        earlier = self._db.query(dict[str, str], sql, (person_id,))
        for merged in [person_id, *(row["person_id"] for row in earlier)]:
            self._db.execute(
                "INSERT INTO person_merges (person_id, into_id, merged_at, merged_by) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (person_id) DO UPDATE SET into_id = excluded.into_id, merged_at = excluded.merged_at, "
                "merged_by = excluded.merged_by, unmerged_at = NULL",
                (merged, into, at, by),
            )
        return self._existing(person_id)

    def unmerge(self, person_id: str) -> Person:
        """Make ``person_id`` their own person again. Raises :class:`RejectedError` when they are not merged."""
        if self._merged_into(person_id) is None:
            raise RejectedError("The person is not merged.")
        self._db.execute("UPDATE person_merges SET unmerged_at = ? WHERE person_id = ?", (now(), person_id))
        return self._existing(person_id)


__all__ = ["PEOPLE_SQL", "NewPerson", "People", "PeopleReader", "Person", "PersonChange", "PersonId", "Role"]
