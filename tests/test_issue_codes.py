"""Every issue code of the workspace: declared once, and explained."""

from rigup.codes import BuildIssueCode, ConfigIssueCode
from vxl_app.settings import UplinkIssueCode
from vxl_spim.codes import SPIMIssueCode
from vxlib.issues import IssueCode, RequestIssueCode

from vxl.acquisition import AcquisitionIssueCode
from vxl.instrument.codes import (
    DeviceIssueCode,
    FileIssueCode,
    ProfileIssueCode,
    StorageIssueCode,
    TaskIssueCode,
    TimelineIssueCode,
)

WORKSPACE = {"rigup", "vxl", "vxl_app", "vxl_spim", "vxlib"}
"""The packages whose codes the docs list. The codes that a package's tests make are not listed."""
ENUMS: list[type[IssueCode]] = [
    BuildIssueCode,
    ConfigIssueCode,
    FileIssueCode,
    DeviceIssueCode,
    ProfileIssueCode,
    TimelineIssueCode,
    TaskIssueCode,
    StorageIssueCode,
    AcquisitionIssueCode,
    SPIMIssueCode,
    RequestIssueCode,
    UplinkIssueCode,
]


def test_every_enum_of_codes_is_listed_here() -> None:
    parts = {enum: enum.__module__.split(".") for enum in IssueCode.__subclasses__()}
    found = {enum for enum, part in parts.items() if part[0] in WORKSPACE and "tests" not in part}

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
