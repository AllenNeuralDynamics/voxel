"""The S3 stores that the hub's acquisitions write to, and their roots. Each computer keeps its own keys."""

from pydantic import Field
from vxlib.schema import FrozenModel
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import now

STORES_SQL = """
CREATE TABLE stores (
    name TEXT PRIMARY KEY CHECK (length(name) > 0),
    endpoint TEXT,
    region TEXT,
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    archived_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
CREATE TABLE store_roots (
    store_name TEXT NOT NULL REFERENCES stores(name),
    label TEXT NOT NULL CHECK (length(label) > 0),
    root TEXT NOT NULL CHECK (length(root) > 0),
    archived_at INTEGER,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE,
    PRIMARY KEY (store_name, label)
) STRICT;
"""
"""The tables of the hub's stores and their roots."""


class Store(FrozenModel):
    """1 S3-compatible store: its name, where it is, and its roots by label, such as ``{"scans": "imaging/scans"}``."""

    name: str = Field(min_length=1)
    endpoint: str | None = Field(default=None, description="The URL of a custom S3 service; leave out for AWS.")
    region: str | None = None
    roots: dict[str, str] = Field(default_factory=dict)


class StoresReader:
    """The stores of the hub's records in ``database``: the reads."""

    def __init__(self, database: DatabaseReader) -> None:
        self._reader = database

    def listed(self) -> dict[str, Store]:
        """Every store that is not archived, by name, with its roots that are not archived."""
        stores = self._reader.query(
            Store, "SELECT name, endpoint, region FROM stores WHERE archived_at IS NULL ORDER BY name"
        )
        roots = self._reader.query(
            dict[str, str], "SELECT store_name, label, root FROM store_roots WHERE archived_at IS NULL ORDER BY label"
        )
        by_store: dict[str, dict[str, str]] = {}
        for row in roots:
            by_store.setdefault(row["store_name"], {})[row["label"]] = row["root"]
        return {store.name: store.model_copy(update={"roots": by_store.get(store.name, {})}) for store in stores}


class Stores(StoresReader):
    """The stores of the hub's records in ``database``: every read, and every change."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._db = database

    def set(self, store: Store, by: str) -> Store:
        """Add ``store``, or make the store of that name what ``store`` says: its place, and its roots. A root that
        ``store`` leaves out is archived."""
        database = self._db
        database.execute(
            "INSERT INTO stores (name, endpoint, region, created_at, created_by) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET endpoint = excluded.endpoint, region = excluded.region, "
            "archived_at = NULL",
            (store.name, store.endpoint, store.region, now(), by),
        )
        for label, root in store.roots.items():
            database.execute(
                "INSERT INTO store_roots (store_name, label, root) VALUES (?, ?, ?) "
                "ON CONFLICT (store_name, label) DO UPDATE SET root = excluded.root, archived_at = NULL",
                (store.name, label, root),
            )
        sql = "SELECT label FROM store_roots WHERE store_name = ? AND archived_at IS NULL"
        for row in database.query(dict[str, str], sql, (store.name,)):
            if row["label"] not in store.roots:
                database.execute(
                    "UPDATE store_roots SET archived_at = ? WHERE store_name = ? AND label = ?",
                    (now(), store.name, row["label"]),
                )
        return store


__all__ = ["STORES_SQL", "Store", "Stores", "StoresReader"]
