"""Every issue code of the workspace: declared once, and explained."""

from rigup.codes import BuildIssueCode, ConfigIssueCode
from vxl_instruments.spim.codes import SPIMIssueCode
from vxlib.issues import IssueCode

from vxl.instrument.codes import (
    DeviceIssueCode,
    FileIssueCode,
    ProfileIssueCode,
    TaskIssueCode,
    TimelineIssueCode,
)
from vxl.records.codes import AcquisitionIssueCode
from vxl.station.codes import StationIssueCode

ENUMS: list[type[IssueCode]] = [
    BuildIssueCode,
    ConfigIssueCode,
    StationIssueCode,
    FileIssueCode,
    DeviceIssueCode,
    ProfileIssueCode,
    TimelineIssueCode,
    TaskIssueCode,
    AcquisitionIssueCode,
    SPIMIssueCode,
]


def test_every_enum_of_codes_is_listed_here() -> None:
    found = {enum for enum in IssueCode.__subclasses__() if enum.__module__.split(".")[-1] == "codes"}

    assert found == set(ENUMS)


def test_no_two_codes_share_a_value() -> None:
    codes = [member.value for enum in ENUMS for member in enum]

    assert len(codes) == len(set(codes))


def test_every_code_is_explained_and_has_a_dot() -> None:
    for enum in ENUMS:
        assert enum.__doc__, enum
        for member in enum:
            assert "." in member.value, member
            assert member.explanation.endswith("."), member
            assert not member.value.startswith("validation."), member
