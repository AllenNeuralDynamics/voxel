"""The S3 stores of a lab: where each is, and the roots (a bucket, or a bucket and prefix) that operators can pick
there. Each computer keeps its own keys for a store, in ``voxel.yaml`` (``machine.store_credentials``) or ``.env``."""

import sqlite3

from pydantic import Field
from vxl_core.files import Database
from vxlib.schema import FrozenModel

from vxl.replication import next_change, now

STORES_SQL = """
-- Stores: the S3 stores that the lab's acquisitions write to. Each computer keeps its own keys.
CREATE TABLE stores (
    name TEXT PRIMARY KEY CHECK (length(name) > 0),
    endpoint TEXT,
    region TEXT,
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE
) STRICT;
CREATE TABLE store_roots (
    store_name TEXT NOT NULL REFERENCES stores(name),
    label TEXT NOT NULL CHECK (length(label) > 0),
    root TEXT NOT NULL CHECK (length(root) > 0),
    archived_at INTEGER,
    change_seq INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (store_name, label)
) STRICT;
"""
"""The tables of the lab's stores and their roots."""


class Store(FrozenModel):
    """1 S3-compatible store: its name, where it is, and its roots by label, such as ``{"scans": "imaging/scans"}``."""

    name: str = Field(min_length=1)
    endpoint: str | None = Field(default=None, description="The URL of a custom S3 service; leave out for AWS.")
    region: str | None = None
    roots: dict[str, str] = Field(default_factory=dict)


class Stores:
    """The stores of the lab's records in ``database``: reads only."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def listed(self) -> dict[str, Store]:
        """Every store that is not archived, by name, with its roots that are not archived."""
        with self._database.transaction() as connection:
            return listed_stores(connection)


def listed_stores(connection: sqlite3.Connection) -> dict[str, Store]:
    """Every store that is not archived, by name, with its roots that are not archived."""
    stores = connection.execute(
        "SELECT name, endpoint, region FROM stores WHERE archived_at IS NULL ORDER BY name"
    ).fetchall()
    roots = connection.execute(
        "SELECT store_name, label, root FROM store_roots WHERE archived_at IS NULL ORDER BY label"
    ).fetchall()
    by_store: dict[str, dict[str, str]] = {}
    for name, label, root in roots:
        by_store.setdefault(name, {})[label] = root
    return {
        row[0]: Store(name=row[0], endpoint=row[1], region=row[2], roots=by_store.get(row[0], {})) for row in stores
    }


def set_store(connection: sqlite3.Connection, store: Store, by: str) -> Store:
    """Add ``store``, or make the store of that name what ``store`` says: its place, and its roots. A root that
    ``store`` leaves out is archived."""
    connection.execute(
        "INSERT INTO stores (name, endpoint, region, created_at, created_by, change_seq) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (name) DO UPDATE SET endpoint = excluded.endpoint, region = excluded.region, archived_at = NULL, "
        "change_seq = excluded.change_seq",
        (store.name, store.endpoint, store.region, now(), by, next_change(connection)),
    )
    for label, root in store.roots.items():
        connection.execute(
            "INSERT INTO store_roots (store_name, label, root, change_seq) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (store_name, label) DO UPDATE SET root = excluded.root, archived_at = NULL, "
            "change_seq = excluded.change_seq",
            (store.name, label, root, next_change(connection)),
        )
    for (label,) in connection.execute(
        "SELECT label FROM store_roots WHERE store_name = ? AND archived_at IS NULL", (store.name,)
    ).fetchall():
        if label not in store.roots:
            connection.execute(
                "UPDATE store_roots SET archived_at = ?, change_seq = ? WHERE store_name = ? AND label = ?",
                (now(), next_change(connection), store.name, label),
            )
    return store


__all__ = ["STORES_SQL", "Store", "Stores"]
