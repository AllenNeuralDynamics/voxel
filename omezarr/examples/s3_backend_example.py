"""S3 storage examples for direct writes and staged uploads. The functions require a configured bucket."""

from pathlib import Path

import numpy as np
from cloudpathlib import S3Path
from ome_zarr_writer import (
    DirectS3,
    OMEZarrWriter,
    S3Store,
    ScaleLevel,
    StagedS3,
    Storage,
    WriterConfig,
)
from ome_zarr_writer.array.ts import TSArrayReader
from vxlib.imaging import Transform
from vxlib.s3 import ProfileCredentials
from vxlib.vector import Vec3D


def write_volume(storage: Storage) -> None:
    """Stream a small volume to `storage` (local, direct-to-S3, or staged)."""
    z, y, x = 64, 512, 512
    cfg = WriterConfig(
        transform=Transform.grid((z, y, x), Vec3D(z=1.0, y=0.5, x=0.5)),
        max_level=ScaleLevel.L3,
    )
    writer = OMEZarrWriter(slots=3)
    try:
        dataset = writer.open_dataset(cfg, storage).target
        for i in range(z):
            with writer.new_frame() as frame:
                frame.fill(i + 1)
    finally:
        writer.release()
    print(f"wrote {z} frames to {dataset}")


def example_direct() -> None:
    """Use the default environment credential selector for the TensorStore backend."""
    write_volume(DirectS3(target=S3Path("s3://my-bucket/experiments/2024.ome.zarr"), store=S3Store()))


def example_profile() -> None:
    """Select a named ~/.aws profile and region for the connection."""
    store = S3Store(region="us-east-1", credentials=ProfileCredentials(name="my-profile"))
    write_volume(DirectS3(target=S3Path("s3://my-bucket/experiment_002.ome.zarr"), store=store))


def example_minio_staged() -> None:
    """S3-compatible endpoint (MinIO / Vast) with local staging before upload."""
    store = S3Store(endpoint="http://localhost:9000", region="us-east-1")
    target = S3Path("s3://my-bucket/minio_experiment.ome.zarr")
    write_volume(
        StagedS3(
            scratch=Path("/tmp/ozw-scratch"),  # noqa: S108 - explicit disposable path for this example
            target=target,
            store=store,
        )
    )


def example_read(target: S3Path, store: S3Store) -> np.ndarray:
    """Read a written dataset's L0 back, reaching S3 via the same `S3Store` connection."""
    return TSArrayReader(target / "0", store).read_3d(z0=0, n=8)


if __name__ == "__main__":
    print("S3 write examples (need real buckets/credentials to run):")
    print("  example_direct()               -- arrays straight to S3, ambient AWS chain")
    print("  example_profile()              -- named ~/.aws profile + region")
    print("  example_minio_staged()         -- S3-compatible endpoint + local staging")
    print("  example_read(target, store)    -- read L0 back via TSArrayReader(store)")
