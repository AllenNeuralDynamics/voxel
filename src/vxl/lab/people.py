"""The people of a lab: who they are, their role, who left, and which names were merged. They live in the lab's
records only; a station reads its copy of them, and adds a person through its outbox.

Nothing is deleted. A person who left keeps a ``left_at``; a merge keeps 1 row per merged person, and an unmerge sets
``unmerged_at``. Records keep the operator id of the time, and a read follows the merge to the person now."""

import sqlite3
from typing import Literal

from pydantic import Field
from vxl_core.errors import NotFoundError, RejectedError
from vxl_core.files import Database
from vxlib.schema import FrozenModel, RandomId, new_id

from vxl.replication import next_change, now

PEOPLE_SQL = """
CREATE TABLE people (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(name) > 0),
    role TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    left_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE
) STRICT;
CREATE TABLE person_merges (
    person_id TEXT PRIMARY KEY REFERENCES people(id),
    into_id TEXT NOT NULL REFERENCES people(id),
    merged_at INTEGER NOT NULL,
    merged_by TEXT NOT NULL,
    unmerged_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE
) STRICT;
"""
"""The tables of people, and of the merges of 2 rows that are 1 person."""


PersonId = RandomId
"""The id of a person: random, never reused. A station makes it for a person whom it adds."""

type Role = Literal["admin", "manager", "operator", "viewer", "client"]
"""What a person may do in the lab. Kept now, checked once people log in."""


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
    """A person to add. ``id`` is made when it is read, so that a station names them before the lab has them, and
    the lab adds them 1 time when the same request comes again."""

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


class People:
    """The people of the lab's records in ``database``: reads only. :class:`~vxl.lab.LabRecords` changes them."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def listed(self) -> list[Person]:
        """Every person, by name."""
        with self._database.transaction() as connection:
            return listed_people(connection)

    def get(self, person_id: str) -> Person | None:
        """The person ``person_id``, or ``None``."""
        with self._database.transaction() as connection:
            return found(connection, person_id)


def listed_people(connection: sqlite3.Connection) -> list[Person]:
    """Every person, by name."""
    rows = connection.execute(f"{_LISTED} ORDER BY p.name COLLATE NOCASE, p.id").fetchall()
    return [Person.model_validate(dict(row)) for row in rows]


def found(connection: sqlite3.Connection, person_id: str) -> Person | None:
    row = connection.execute(f"{_LISTED} WHERE p.id = ?", (person_id,)).fetchone()
    return None if row is None else Person.model_validate(dict(row))


def add(connection: sqlite3.Connection, person: NewPerson, by: str) -> Person:
    """Add ``person``. A person with that id stays as they are, so that a request sent twice adds them 1 time. 2
    people may have the same name: a merge makes them 1."""
    connection.execute(
        "INSERT INTO people (id, name, role, created_at, created_by, change_seq) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (id) DO NOTHING",
        (person.id, person.name.strip(), person.role, now(), by, next_change(connection)),
    )
    return _found(connection, person.id)


def change(connection: sqlite3.Connection, person_id: str, change: PersonChange) -> Person:
    """Rename a person, give them another role, or mark that they left or came back."""
    row = connection.execute("SELECT name, role, left_at FROM people WHERE id = ?", (person_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"No person {person_id}.")
    left_at = row["left_at"] if change.left is None else (row["left_at"] or now()) if change.left else None
    connection.execute(
        "UPDATE people SET name = ?, role = ?, left_at = ?, change_seq = ? WHERE id = ?",
        ((change.name or row["name"]).strip(), change.role or row["role"], left_at, next_change(connection), person_id),
    )
    return _found(connection, person_id)


def merge(connection: sqlite3.Connection, person_id: str, into: str, by: str) -> Person:
    """Make ``person_id`` the same person as ``into``. People merged into ``person_id`` before now point to ``into``
    too. Raises :class:`NotFoundError` for an unknown person, and :class:`RejectedError` for a merge into oneself or
    into a merged person."""
    for known in (person_id, into):
        _found(connection, known)
    if person_id == into:
        raise RejectedError("A person cannot be merged into themself.")
    if _merged_into(connection, into) is not None:
        raise RejectedError("Merge into the person they were merged into.")
    at = now()
    earlier = connection.execute(
        "SELECT person_id FROM person_merges WHERE into_id = ? AND unmerged_at IS NULL", (person_id,)
    ).fetchall()
    for merged in [person_id, *(row[0] for row in earlier)]:
        connection.execute(
            "INSERT INTO person_merges (person_id, into_id, merged_at, merged_by, change_seq) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (person_id) DO UPDATE SET into_id = excluded.into_id, merged_at = excluded.merged_at, "
            "merged_by = excluded.merged_by, unmerged_at = NULL, change_seq = excluded.change_seq",
            (merged, into, at, by, next_change(connection)),
        )
    return _found(connection, person_id)


def unmerge(connection: sqlite3.Connection, person_id: str) -> Person:
    """Make ``person_id`` their own person again. Raises :class:`RejectedError` when they are not merged."""
    if _merged_into(connection, person_id) is None:
        raise RejectedError("The person is not merged.")
    connection.execute(
        "UPDATE person_merges SET unmerged_at = ?, change_seq = ? WHERE person_id = ?",
        (now(), next_change(connection), person_id),
    )
    return _found(connection, person_id)


def _found(connection: sqlite3.Connection, person_id: str) -> Person:
    person = found(connection, person_id)
    if person is None:
        raise NotFoundError(f"No person {person_id}.")
    return person


def _merged_into(connection: sqlite3.Connection, person_id: str) -> str | None:
    row = connection.execute(
        "SELECT into_id FROM person_merges WHERE person_id = ? AND unmerged_at IS NULL", (person_id,)
    ).fetchone()
    return None if row is None else str(row[0])


__all__ = ["PEOPLE_SQL", "NewPerson", "People", "Person", "PersonChange", "PersonId", "Role"]
