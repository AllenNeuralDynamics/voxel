---
state: draft
---

# ome-zarr-writer

ome-zarr-writer turns a stream of two-dimensional camera frames into a Zarr v3 dataset with OME-NGFF v0.5 metadata.
It processes batches during capture, so the caller can write a volume without holding the entire image in memory.
Worker processes build the multiscale pyramid and compress it, which keeps that work off the capture process. A
dataset can go to a local filesystem or to S3.

> ome-zarr-writer is under active development. Its API and output policy may change before the first stable release.

## Write a small image

Install an array backend first: `uv sync --package ome-zarr-writer --extra ts` installs TensorStore, the default.
Save this example to a Python file and run it in that environment. It writes four 64 × 64 frames, each filled with
its frame number starting at one. The transform sets the frame spacing and pixel size in micrometers. The example
asks for one downsampled level in addition to the full-resolution array.

```python
from pathlib import Path

from ome_zarr_writer import Dtype, Local, OMEZarrWriter, ScaleLevel, WriterSettings
from vxlib.vector import IVec2D, Vec3D
from vxlib.imaging import Transform


def main():
    shape = (4, 64, 64)
    transform = Transform.grid(shape, Vec3D(z=1.0, y=0.5, x=0.5))
    writer = OMEZarrWriter(slots=2)

    try:
        location = writer.open_image(
            Local(target=Path("experiment") / "volume"),
            size=IVec2D(x=64, y=64),
            dtype=Dtype.UINT16,
            transform=transform,
            settings=WriterSettings(max_level=ScaleLevel.L1, batch_frames=2),
            ram_bytes=0,  # The fixed slot count sets the buffer size in this example.
        )
        for number in range(1, shape[0] + 1):
            with writer.new_frame() as frame:
                frame.fill(number)
        writer.close_image()
    finally:
        writer.release()

    print(location.target)


if __name__ == "__main__":
    main()
```

`open_image()` returns the actual dataset location, here `experiment/volume.ome.zarr`. Fill each frame within the
`new_frame()` context. `close_image()` finishes pending writes and staged uploads and keeps the buffers for another
image. `release()` closes any open image and frees those resources. The main guard lets the writer start worker
processes when the file is run as a script.

## From frames to a dataset

Frames collect in a bounded ring of batch buffers in shared memory. One worker process per buffer slot downsamples,
compresses, and writes each batch while the caller supplies more frames.

```text
2D frames ──► shared-memory ring ──► worker per slot ──► full resolution + pyramid ──► array backend
                                                                                        ├──► local dataset
                                                                                        ├──► S3 dataset (direct)
                                                                                        └──► local staging ──► S3 upload
```

A clean exit from `new_frame()` advances the frame index. If the caller raises inside the block, the same index is
available to retry. To read pixels afterward, take a read-only lease with `latest_frame()` between writes and close
it when finished.

The writer checks capacity at the first frame of each batch. With `when_full="wait"` it waits for a reusable slot.
With `"drop"` it accepts the whole batch into scratch memory and leaves its region of the dataset at the fill value.
Voxel uses the waiting policy for step scans and the dropping policy for sweep scans. A reader that holds a frame
lease can keep a slot busy even after its write completes. After a dropped frame, `latest_frame()` returns `None`;
`writer.dropped` lists the dropped frames as inclusive ranges while the image is open.

## Configuring a dataset

`open_image()` takes the frame size, pixel type, spatial transform, and `WriterSettings`. The transform gives the
frame count and maps pixel indices to space; the frame size must match its rows and columns. For a fully specified
dataset, pass a frozen `WriterConfig(transform=..., dtype=..., ...)` and storage to `open_dataset()`, which uses the
supplied pyramid depth as given.

| Writer setting       | Default     | Meaning                                                                                   |
| -------------------- | ----------- | ----------------------------------------------------------------------------------------- |
| `max_level`          | `L7`        | Deepest requested level. `open_image()` reduces it for small frames.                      |
| `compression`        | `blosc.lz4` | Codec for inner chunks.                                                                   |
| `downscale_type`     | `gaussian`  | Pyramid reduction. Also accepts `mean`, `min`, and `max`.                                 |
| `target_shard_gb`    | `1.0`       | Target shard size in GiB, used to choose the lateral extent.                              |
| `shard_frame_chunks` | `1`         | Number of frame-axis chunks used to align batches.                                        |
| `batch_frames`       | `128`       | Requested batch depth, rounded up to a multiple of `shard_frame_chunks × 2^max_level`.    |

Each dataset contains OME-NGFF group metadata and one Zarr v3 array per scale level. At close, the writer also
attempts to save the resolved configuration and per-batch timings to `metrics.json`.

## Choosing storage

Storage values make each write path explicit:

| Storage    | Behavior                                                                          | Requirements                               |
| ---------- | --------------------------------------------------------------------------------- | ------------------------------------------ |
| `Local`    | Writes to a filesystem path                                                       | The selected array backend                 |
| `DirectS3` | Writes arrays and metadata directly to S3                                         | `S3Store` and backend S3 support           |
| `StagedS3` | Writes shards to local scratch, uploads them with s5cmd, then evicts each upload  | The `s3` extra and enough scratch space    |

```python
from pathlib import Path

from cloudpathlib import S3Path
from ome_zarr_writer import S3Store, StagedS3

storage = StagedS3(
    target=S3Path("s3://my-bucket/acquisitions/stack"),
    scratch=Path("/fast/scratch/stack.ome.zarr"),
    store=S3Store(region="us-east-1"),
)
```

`S3Store` selects the endpoint, region, and credential source without storing secret keys. Staging can help when
camera hosts have fast local disks and object storage throughput varies. `StagingConfig.max_pending` bounds the
queued uploads. A failed upload is reported, and its staged shard stays on local disk rather than being evicted.

## Array backends

TensorStore is the default. The zarr-python backend uses the zarrs Rust codec pipeline. Both currently support local
and direct S3 targets.

```python
from ome_zarr_writer import OMEZarrWriter
from ome_zarr_writer.array import ArrayWriter

writer = OMEZarrWriter(backend=ArrayWriter.Backend.ZARRS, slots=3)
```

Each backend, and staged S3 uploads, come from a package extra:

```bash
uv sync --extra ts       # TensorStore
uv sync --extra zarrs    # zarr-python + zarrs
uv sync --extra s3       # cloudpathlib S3 support and s5cmd for staged uploads
```

## Sizing the buffer ring

The caller decides how much memory the writer may use, or how many slots it allocates. `ram_bytes` sets the budget
for a new ring. The writer estimates the cost of each slot, including its shared memory, the worker's float32
pyramid, and its largest output cast. It selects between two and four slots from the budget, then checks that many
fit in the RAM available now. An insufficient budget raises `RingBudgetExceededError`, and insufficient available
RAM raises `RingMemoryUnavailableError`.

Passing `slots=` to the constructor fixes the depth and bypasses automatic sizing. A healthy ring is reused when the
batch shape, pyramid depth, and pixel type match, even if the next image has a different frame count or RAM budget.

## ome-zarr-writer inside Voxel

A writer on each camera's host produces the dataset. The instrument coordinates capture, and the station keeps
the run's history. The [acquisition record](../../overview/concepts.md#acquisitions) connects images to their visits, channels, and
cameras and gives readers each image's location and transform. Runnable local, S3, and Neuroglancer examples live in
`omezarr/examples/` in the repository.
