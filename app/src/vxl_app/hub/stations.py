"""The stations of a hub: who joined, with which token, and the join codes that wait to be used. These rows are the
hub's own: a station's replica of the hub never has them."""

import hashlib
import secrets
from dataclasses import dataclass
from typing import Any

from vxlib.domain import VOXEL
from vxlib.domain.metadata import IMAGING_TYPE_ID
from vxlib.sqlite import Database

from vxl_app.db.base import now
from vxl_app.hub.metadata_types import MetadataTypes

STATIONS_SQL = """
-- The hub's own: never replicated to a station.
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
"""The tables of the hub's stations and join codes."""


CODE_LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
"""The letters of a join code: digits and capitals, without 0, O, 1, I and L, which a person mixes up."""


CODE_LIFETIME_S = 3600.0
"""How long a join code works."""


@dataclass(frozen=True)
class HubStation:
    """1 station that may uplink. ``local`` stations run on the hub's own computer and have no token."""

    id: str
    name: str
    host: str
    version: str
    local: bool
    last_seen_at: int | None


class HubStations:
    """The stations of the hub's records in ``database``, and the join codes. A join and the station of this computer
    make the station offer Imaging, through the metadata registry."""

    def __init__(self, database: Database) -> None:
        self._database = database
        self._types = MetadataTypes(database)

    def invite(self, name: str) -> str:
        """A new join code for the station ``name``, such as ``K7QF-2M9X``. It works once, for
        :data:`CODE_LIFETIME_S`. A new code for the same name replaces the old one. Raises :class:`ValueError` when a
        station has that name already."""
        code = "".join(secrets.choice(CODE_LETTERS) for _ in range(8))
        if self._database.scalar(bool, "SELECT EXISTS (SELECT 1 FROM stations WHERE name = ?)", (name,)):
            raise ValueError(f"The hub has a station named {name} already.")
        self._database.execute(
            "INSERT INTO join_codes (name, code_check, expires_at) VALUES (?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET code_check = excluded.code_check, expires_at = excluded.expires_at",
            (name, _check(code), now() + round(CODE_LIFETIME_S * 1e6)),
        )
        return f"{code[:4]}-{code[4:]}"

    def join(self, code: str, station_id: str, host: str, version: str) -> str | None:
        """Use ``code`` for the station ``station_id``: the station's new token, or ``None`` when the code is wrong,
        used or too old. A station that is in the hub already cannot join again: remove it first."""
        found = _check(code.replace("-", "").strip().upper())
        token = secrets.token_urlsafe(32)
        rows = self._database.execute_returning(
            dict[str, Any], "DELETE FROM join_codes WHERE code_check = ? RETURNING name, expires_at", (found,)
        )
        if not rows or rows[0]["expires_at"] < now():
            return None
        if self.contains(station_id):
            return None
        self._database.execute(
            "INSERT INTO stations (id, name, host, version, token_check, joined_at) VALUES (?, ?, ?, ?, ?, ?)",
            (station_id, rows[0]["name"], host, version, _check(token), now()),
        )
        self._types.link_station(station_id, IMAGING_TYPE_ID, VOXEL)
        return token

    def knows(self, station_id: str, token: str) -> bool:
        """Whether ``token`` is the token of the station ``station_id``."""
        rows = self._database.query(
            dict[str, str | None], "SELECT token_check FROM stations WHERE id = ?", (station_id,)
        )
        check = rows[0]["token_check"] if rows else None
        return check is not None and secrets.compare_digest(check, _check(token))

    def add_local(self, station_id: str, name: str) -> None:
        """Add the station on the hub's own computer, which needs no token, or give it its name now."""
        known = self.contains(station_id)
        self._database.execute(
            "INSERT INTO stations (id, name, joined_at) VALUES (?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET name = excluded.name",
            (station_id, name, now()),
        )
        if not known:
            self._types.link_station(station_id, IMAGING_TYPE_ID, VOXEL)

    def seen(self, station_id: str, host: str, version: str) -> None:
        """The station uplinked now, from ``host``, on ``version``."""
        self._database.execute(
            "UPDATE stations SET host = ?, version = ?, last_seen_at = ? WHERE id = ?",
            (host, version, now(), station_id),
        )

    def remove(self, station_id: str) -> bool:
        """Take the station ``station_id`` out of the hub, and drop a join code for its name. Its token stops working.
        ``False`` when the hub has no such station."""
        station = self._database.execute_returning(
            dict[str, Any], "DELETE FROM stations WHERE id = ? RETURNING name", (station_id,)
        )
        if station:
            self._database.execute("DELETE FROM join_codes WHERE name = ?", (station[0]["name"],))
        return bool(station)

    def contains(self, station_id: str) -> bool:
        return self._database.scalar(bool, "SELECT EXISTS (SELECT 1 FROM stations WHERE id = ?)", (station_id,))

    def listed(self) -> list[HubStation]:
        """Every station, by name."""
        return self._database.query(
            HubStation,
            "SELECT id, name, host, version, token_check IS NULL AS local, last_seen_at FROM stations ORDER BY name",
        )

    def invited(self) -> list[tuple[str, int]]:
        """Each name with a join code that still works, and when it stops working (microseconds since 1970)."""
        rows = self._database.query(
            dict[str, Any], "SELECT name, expires_at FROM join_codes WHERE expires_at >= ? ORDER BY name", (now(),)
        )
        return [(row["name"], row["expires_at"]) for row in rows]


def _check(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


__all__ = ["CODE_LETTERS", "CODE_LIFETIME_S", "STATIONS_SQL", "HubStation", "HubStations"]
