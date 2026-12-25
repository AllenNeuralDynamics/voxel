from vxlib.domain.metadata import imaging_schema

IMAGING_VERSION_1 = "6ee348b2b8416cbb88ec41515d005364ce802b8e43b087da462b9178c83f419b"
"""The hash of version 1 of Voxel's Imaging type, as labs keep it."""


def test_the_imaging_schema_is_still_version_1() -> None:
    assert imaging_schema().hash == IMAGING_VERSION_1, (
        "ImagingMetadata, or the JSON Schema that Pydantic makes of it, changed: labs keep version 1 by its hash"
    )
