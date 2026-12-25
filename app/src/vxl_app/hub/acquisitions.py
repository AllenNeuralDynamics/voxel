"""Rebuildable Station index and the Hub's registry of additional copies."""

from typing import Any

from pydantic import TypeAdapter
from vxlib.domain.acquisition import Acquisition
from vxlib.domain.storage import ImageLocation, LocationRole
from vxlib.issues import NotFoundError, RejectedError
from vxlib.schema import FrozenModel, new_id
from vxlib.sqlite import Database, DatabaseReader

from vxl_app.db.base import now
from vxl_app.hub.procedures import Procedures

_ADDRESS = TypeAdapter(ImageLocation)


class Location(FrozenModel):
    id: str
    acquisition_id: str
    address: ImageLocation
    original: bool
    created_at: int
    created_by: str
    retired_at: int | None
    retired_by: str | None


class AcquisitionsReader:
    def __init__(self, database: DatabaseReader) -> None:
        self._reader = database

    def station(self, acquisition_id: str) -> str | None:
        found = self._reader.query(dict[str, str], "SELECT station_id FROM acquisitions WHERE id=?", (acquisition_id,))
        return found[0]["station_id"] if found else None

    def cursor(self, source: str) -> int:
        return self._reader.scalar(
            int,
            "SELECT coalesce(max(seq),0) FROM replica_cursors WHERE source_id=? AND table_name='acquisitions'",
            (source,),
        )

    def locations(self, acquisition_id: str, history: bool = False) -> list[Location]:
        if self.station(acquisition_id) is None:
            raise NotFoundError("Unknown acquisition.")
        rows = self._reader.query(
            dict[str, Any],
            "SELECT id,acquisition_id,address,original,created_at,created_by,retired_at,retired_by "
            "FROM locations WHERE acquisition_id=? AND (? OR retired_at IS NULL) ORDER BY created_at,id",
            (acquisition_id, int(history)),
        )
        return [Location.model_validate({**row, "address": _ADDRESS.validate_json(row["address"])}) for row in rows]


class Acquisitions(AcquisitionsReader):
    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._db = database
        self._procedures = Procedures(database)

    def register(self, acquisition_id: str, address: ImageLocation, by: str, *, original: bool = False) -> Location:
        """Original destinations come from the instrument. People register complete copies."""
        if address.role == LocationRole.STAGING:
            raise RejectedError("Scratch is not a readable copy.")
        if not original:
            if address.kind == "local" and not address.computer_id:
                raise RejectedError("A local copy needs a computer ID.")
            address = address.model_copy(update={"role": LocationRole.REPLICA})
        for existing in self.locations(acquisition_id, history=True):
            old = existing.address
            same = (
                old.kind == "object"
                and address.kind == "object"
                and (old.store, old.bucket, old.key) == (address.store, address.bucket, address.key)
            ) or (
                old.kind == "local"
                and address.kind == "local"
                and (old.computer_id or old.host, old.path) == (address.computer_id or address.host, address.path)
            )
            if same and (not existing.retired_at or (original and existing.original)):
                return existing
        created = Location(
            id=new_id(),
            acquisition_id=acquisition_id,
            address=address,
            original=original,
            created_at=now(),
            created_by=by,
            retired_at=None,
            retired_by=None,
        )
        self._db.execute(
            "INSERT INTO locations(id,acquisition_id,address,original,created_at,created_by) VALUES(?,?,?,?,?,?)",
            (created.id, acquisition_id, address.model_dump_json(), int(original), created.created_at, by),
        )
        return created

    def retire(self, acquisition_id: str, location_id: str, by: str) -> None:
        if not self._db.execute(
            "UPDATE locations SET retired_at=coalesce(retired_at,?),retired_by=coalesce(retired_by,?) "
            "WHERE acquisition_id=? AND id=?",
            (now(), by, acquisition_id, location_id),
        ):
            raise NotFoundError("Unknown location.")

    def index(self, station_id: str, source: str, rows: list[tuple[int, Acquisition]]) -> None:
        """Index a page and its cursor in the same Hub transaction."""
        for _, run in rows:
            aid = str(run.id)
            self._db.execute(
                "INSERT INTO acquisitions(id,station_id) VALUES(?,?) ON CONFLICT DO NOTHING", (aid, station_id)
            )
            if self.station(aid) != station_id:
                raise RejectedError("Two Stations claim the same acquisition.")
            for root in run.roots:
                if root.role != LocationRole.STAGING:
                    self.register(aid, root, station_id, original=True)
            self._procedures.index_imaging(station_id, run)
        if rows:
            self._db.execute(
                "INSERT INTO replica_cursors(source_id,table_name,seq) VALUES(?,'acquisitions',?) "
                "ON CONFLICT(source_id,table_name) DO UPDATE SET seq=max(seq,excluded.seq)",
                (source, rows[-1][0]),
            )


ACQUISITIONS_SQL = """
CREATE TABLE acquisitions(
    id TEXT PRIMARY KEY,
    station_id TEXT NOT NULL,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
CREATE TABLE locations(
    id TEXT PRIMARY KEY,
    acquisition_id TEXT NOT NULL REFERENCES acquisitions(id),
    address TEXT NOT NULL,
    original INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    retired_at INTEGER,
    retired_by TEXT,
    change_seq INTEGER NOT NULL DEFAULT 0 UNIQUE
) STRICT;
CREATE UNIQUE INDEX active_location ON locations(acquisition_id,address) WHERE retired_at IS NULL;
"""
