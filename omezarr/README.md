# ome-zarr-writer

**Stream microscopy frames into sharded, multiscale OME-Zarr datasets while acquisition continues.**

ome-zarr-writer accepts one two-dimensional frame at a time, assembles bounded batches in shared memory, and builds
an OME-NGFF v0.5 pyramid in worker processes. It writes Zarr v3 datasets to a local filesystem or S3 without placing
downsampling and compression work on the capture process.

> [!WARNING]
> ome-zarr-writer is under active development. Its API and output policy may change before the first stable release.

## Install

From the Voxel workspace root, with the TensorStore backend:

```bash
uv sync --package ome-zarr-writer --extra ts
```

Runnable local, S3, and Neuroglancer examples live in [`examples/`](examples/).

## Documentation

The guide covers writing a dataset, the writer's settings, storage choices, array backends, and sizing the buffer
ring:
[ome-zarr-writer in the Voxel docs](https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/packages/ome-zarr-writer/index.md).

ome-zarr-writer is part of the [Voxel](../) project and is available under its [MIT license](../LICENSE).
