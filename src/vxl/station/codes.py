"""The codes of the issues that the station reports."""

from vxlib.issues import IssueCode


class StationIssueCode(IssueCode):
    """Checks of the station's settings and of its instrument folders."""

    STATION_LOAD = "station.load", "`station.yaml` could not be read, or it does not validate."
    STATION_METADATA_SCHEMA = (
        "station.metadata_schema",
        "A metadata form names a class that cannot be loaded. The station leaves that form out of its menu.",
    )
    TARGET_NOT_FOUND = "target.not_found", "No instrument folder has that name."


__all__ = ["StationIssueCode"]
