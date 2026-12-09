"""Unit tests for storage: variant invariants, and the writer's `.ome.zarr` dataset naming.

The 'unit' tier exemplar: fast and hermetic (no I/O, no network, no Docker), so it runs on every
push. Contrast with `test_s3.py`, the 'integration' (`slow`) tier that needs a live endpoint.
"""

from pathlib import Path

import pytest
from cloudpathlib import S3Path
from ome_zarr_writer.storage import DirectS3, S3Store
from ome_zarr_writer.writer import _as_ome_zarr
from pydantic import ValidationError


def test_a_direct_object_store_refuses_a_scratch_folder() -> None:
    with pytest.raises(ValidationError, match="scratch"):
        DirectS3.model_validate({"target": S3Path("s3://b/k"), "store": S3Store(), "scratch": Path("/s")})


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        (Path("/data/exp"), Path("/data/exp.ome.zarr")),
        (Path("/data/exp.ome.zarr"), Path("/data/exp.ome.zarr")),  # idempotent
        (S3Path("s3://bucket/exp"), S3Path("s3://bucket/exp.ome.zarr")),
    ],
)
def test_writer_names_dataset_with_ome_zarr(base: Path | S3Path, expected: Path | S3Path) -> None:
    assert _as_ome_zarr(base) == expected
