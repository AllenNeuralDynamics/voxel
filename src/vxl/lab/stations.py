"""The stations of a lab: who joined, with which token, and the join codes that wait to be used. These rows are the
lab's own: a station's copy of the lab never has them.

The lab's copy of each station's records (:class:`StationCopies`): a ``records.sqlite3`` per station with the same
tables as the station's, so the routes that read a station's records read a copy unchanged. A page item is 1 row as
the station stores it. A copy has the database id of the station's records, and keeps where it is in
``replica_cursors``, moved in the same transaction as the rows. When the station sends rows of another database, the
copy starts again. The lab refuses a station of another Voxel version, so a row always has the copy's columns."""

import hashlib
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vxl_core.files import Database
from vxl_core.metadata import IMAGING_TYPE_ID, VOXEL

from vxl.lab.metadata import link_station
from vxl.replication import clear_rows, database_id, move_replica_cursor, now, replica_cursors, write_rows
from vxl.station.records import STATION_RECORD_TABLES, open_records

STATIONS_SQL = """
-- The lab's own: never copied to a station.
CREATE TABLE stations (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    host TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    token_check TEXT,
    joined_at INTEGER NOT NULL,
    last_seen_at INTEGER
) STRICT;
CREATE TABLE join_codes (
    name TEXT PRIMARY KEY,
    code_check TEXT NOT NULL UNIQUE,
    expires_at INTEGER NOT NULL
) STRICT;
"""
"""The tables of the lab's stations and join codes."""


CODE_LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
"""The letters of a join code: digits and capitals, without 0, O, 1, I and L, which a person mixes up."""


CODE_LIFETIME_S = 3600.0
"""How long a join code works."""


@dataclass(frozen=True)
class LabStation:
    """1 station that may uplink. ``local`` stations run on the lab's own computer and have no token."""

    id: str
    name: str
    host: str
    version: str
    local: bool
    last_seen_at: int | None


class LabStations:
    """The stations of the lab's records in ``database``, and the join codes. Each call is 1 transaction. A join and
    the station of this computer change copied rows (the procedure types a station offers): call them through
    :class:`~vxl.lab.LabRecords`, which tells its readers."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def invite(self, name: str) -> str:
        """A new join code for the station ``name``, such as ``K7QF-2M9X``. It works once, for
        :data:`CODE_LIFETIME_S`. A new code for the same name replaces the old one. Raises :class:`ValueError` when a
        station has that name already."""
        code = "".join(secrets.choice(CODE_LETTERS) for _ in range(8))
        with self._database.transaction() as connection:
            if connection.execute("SELECT 1 FROM stations WHERE name = ?", (name,)).fetchone():
                raise ValueError(f"The lab has a station named {name} already.")
            connection.execute(
                "INSERT INTO join_codes (name, code_check, expires_at) VALUES (?, ?, ?) "
                "ON CONFLICT (name) DO UPDATE SET code_check = excluded.code_check, expires_at = excluded.expires_at",
                (name, _check(code), now() + round(CODE_LIFETIME_S * 1e6)),
            )
        return f"{code[:4]}-{code[4:]}"

    def join(self, code: str, station_id: str, host: str, version: str) -> str | None:
        """Use ``code`` for the station ``station_id``: the station's new token, or ``None`` when the code is wrong,
        used or too old. A station that is in the lab already cannot join again: remove it first."""
        found = _check(code.replace("-", "").strip().upper())
        token = secrets.token_urlsafe(32)
        with self._database.transaction() as connection:
            row = connection.execute(
                "DELETE FROM join_codes WHERE code_check = ? RETURNING name, expires_at", (found,)
            ).fetchone()
            if row is None or row[1] < now():
                return None
            if connection.execute("SELECT 1 FROM stations WHERE id = ?", (station_id,)).fetchone():
                return None
            connection.execute(
                "INSERT INTO stations (id, name, host, version, token_check, joined_at) VALUES (?, ?, ?, ?, ?, ?)",
                (station_id, row[0], host, version, _check(token), now()),
            )
            link_station(connection, station_id, IMAGING_TYPE_ID, VOXEL)
        return token

    def knows(self, station_id: str, token: str) -> bool:
        """Whether ``token`` is the token of the station ``station_id``."""
        with self._database.transaction() as connection:
            row = connection.execute("SELECT token_check FROM stations WHERE id = ?", (station_id,)).fetchone()
        return row is not None and row[0] is not None and secrets.compare_digest(row[0], _check(token))

    def add_local(self, station_id: str, name: str) -> None:
        """Add the station on the lab's own computer, which needs no token, or give it its name now."""
        with self._database.transaction() as connection:
            known = connection.execute("SELECT 1 FROM stations WHERE id = ?", (station_id,)).fetchone()
            connection.execute(
                "INSERT INTO stations (id, name, joined_at) VALUES (?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET name = excluded.name",
                (station_id, name, now()),
            )
            if known is None:
                link_station(connection, station_id, IMAGING_TYPE_ID, VOXEL)

    def seen(self, station_id: str, host: str, version: str) -> None:
        """The station uplinked now, from ``host``, on ``version``."""
        with self._database.transaction() as connection:
            connection.execute(
                "UPDATE stations SET host = ?, version = ?, last_seen_at = ? WHERE id = ?",
                (host, version, now(), station_id),
            )

    def remove(self, name: str) -> bool:
        """Take the station ``name`` out of the lab, and drop a join code for that name. Its token stops working.
        ``False`` when the lab has neither."""
        with self._database.transaction() as connection:
            station = connection.execute("DELETE FROM stations WHERE name = ? RETURNING id", (name,)).fetchone()
            code = connection.execute("DELETE FROM join_codes WHERE name = ? RETURNING name", (name,)).fetchone()
        return station is not None or code is not None

    def listed(self) -> list[LabStation]:
        """Every station, by name."""
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT id, name, host, version, token_check IS NULL, last_seen_at FROM stations ORDER BY name"
            ).fetchall()
        return [LabStation(row[0], row[1], row[2], row[3], bool(row[4]), row[5]) for row in rows]

    def invited(self) -> list[tuple[str, int]]:
        """Each name with a join code that still works, and when it stops working (microseconds since 1970)."""
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT name, expires_at FROM join_codes WHERE expires_at >= ? ORDER BY name", (now(),)
            ).fetchall()
        return [(row[0], row[1]) for row in rows]


def _check(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


TABLES = {table.name: table for table in STATION_RECORD_TABLES}
"""The tables that a copy holds, by name."""


class StationCopies:
    """The copies under ``stations`` (the ``stations/`` folder of the Voxel home): ``<id>/records.sqlite3`` each.
    The station ``local_id`` runs on this computer, when there is one, and writes that file itself: the lab only reads
    it, and never copies it."""

    def __init__(self, stations: Path, local_id: str | None) -> None:
        self.stations = stations
        self.local_id = local_id

    def path(self, station_id: str) -> Path:
        """Where the records of ``station_id`` are, whether the file exists or not."""
        return self.stations / station_id / "records.sqlite3"

    def cursors(self, station_id: str) -> tuple[str, dict[str, int]] | None:
        """The database id of the copy of ``station_id``, and where it is in each table; ``None`` when there is no
        copy. Never for the local station, whose file is its own."""
        path = self.path(station_id)
        if station_id == self.local_id or not path.exists():
            return None
        with open_records(path).transaction() as connection:
            source = database_id(connection)
            return source, replica_cursors(connection, source, STATION_RECORD_TABLES)

    def write(self, station_id: str, source_id: str, table: str, items: list[dict[str, Any]]) -> None:
        """Write the rows of 1 page of ``table`` into the copy, and move its cursor. Rows of another database than
        the copy's start the copy again. Raises :class:`ValueError` for the local station (its file is the station's
        own), and for an unknown table; and :class:`sqlite3.Error` for a row that does not fit."""
        if station_id == self.local_id:
            raise ValueError(f"station {station_id} runs on this computer: the lab never writes its records")
        if (copied := TABLES.get(table)) is None:
            raise ValueError(f"no table {table} in a copy")
        with open_records(self.path(station_id)).transaction() as connection:
            if database_id(connection) != source_id:
                for each in STATION_RECORD_TABLES:
                    clear_rows(connection, each)
                connection.execute("DELETE FROM replica_cursors")
                connection.execute("UPDATE identity SET database_id = ?", (source_id,))
            if items:
                write_rows(connection, copied, items)
                move_replica_cursor(connection, source_id, copied, max(int(i[copied.counter]) for i in items))


__all__ = ["CODE_LETTERS", "CODE_LIFETIME_S", "STATIONS_SQL", "TABLES", "LabStation", "LabStations", "StationCopies"]
