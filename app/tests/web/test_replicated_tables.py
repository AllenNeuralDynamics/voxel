"""The messages name the replicated tables, and the records of the app define them."""

from typing import get_args

from vxl_app.db.replication import HubTable, StationTable
from vxl_app.hub.db import HUB_RECORD_TABLES
from vxl_app.station.db import STATION_RECORD_TABLES


def test_the_records_replicate_the_tables_that_the_protocol_names() -> None:
    assert [table.name for table in STATION_RECORD_TABLES] == list(get_args(StationTable.__value__))
    assert [table.name for table in HUB_RECORD_TABLES] == list(get_args(HubTable.__value__))
