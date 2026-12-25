"""Example: a basic streaming acquisition to a local OME-Zarr.

Writes a small volume frame-by-frame through `OMEZarrWriter`, then reads level 0
back with `TSArrayReader` and checks the per-frame content.
"""

import tempfile
from pathlib import Path

from ome_zarr_writer import Local, OMEZarrWriter, ScaleLevel, WriterConfig
from ome_zarr_writer.array.ts import TSArrayReader
from vxlib.imaging import Transform
from vxlib.vector import Vec3D


def main(directory: Path | None = None, filename: str = "stack") -> None:
    z, y, x = 16, 64, 64
    directory = Path(tempfile.mkdtemp()) if directory is None else directory
    storage = Local(target=directory / filename)  # the writer appends the .ome.zarr suffix

    cfg = WriterConfig(
        transform=Transform.grid((z, y, x), Vec3D(z=1.0, y=0.5, x=0.5)),
        max_level=ScaleLevel.L2,
        batch_frames=8,
    )

    writer = OMEZarrWriter(slots=2)
    try:
        dataset = writer.open_dataset(cfg, storage).target
        for i in range(z):
            with writer.new_frame() as frame:
                frame.fill(i + 1)
    finally:
        writer.release()

    l0 = TSArrayReader(dataset / "0").read_3d(z0=0, z1=z)
    assert l0.shape == (z, y, x), l0.shape
    assert int(l0[0].max()) == 1
    assert int(l0[z - 1].max()) == z
    print(f"wrote + verified {z} frames at {dataset}")


if __name__ == "__main__":
    from datetime import datetime

    main(directory=Path(__file__).parent / "tmp", filename=datetime.now().astimezone().strftime("%Y%m%d_%H%M%S"))
