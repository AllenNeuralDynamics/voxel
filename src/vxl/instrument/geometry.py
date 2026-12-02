"""Map array indices (frame, row, column) to pixel centers in specimen µm.

The stage position locates the center of the full sensor. Detector orientation
sets the directions of rows and columns, and the scan supplies the frame axis.
"""

from dataclasses import dataclass

from vxlib.vector import Transform, Vec3D

from vxl.devices.camera import AreaROI, CameraSensor
from vxl.optics import SpecimenAxis

_ZERO = Vec3D(z=0.0, y=0.0, x=0.0)


def camera_frame(axes: tuple[Vec3D, Vec3D], sensor: CameraSensor, roi: AreaROI, *, binning: int = 1) -> Transform:
    """Locate a single frame with the stage at the origin.

    ``axes`` gives the specimen displacement per sensor µm along width, then height.
    The ROI is in unbinned sensor pixels. Binning scales the pixel steps and keeps
    the ROI centered at its original offset from the sensor center.
    """
    along_x, along_y = axes
    pixel, size = sensor.pixel_um, sensor.size_px
    x_step, y_step = along_x * (pixel.x * binning), along_y * (pixel.y * binning)
    nx, ny = roi.w // binning, max(roi.h // binning, 1)
    # How far the read-out region's center sits from the sensor's center.
    center = along_x * ((roi.x + roi.w / 2 - size.x / 2) * pixel.x) + along_y * (
        (roi.y + roi.h / 2 - size.y / 2) * pixel.y
    )
    origin = center - x_step * ((nx - 1) / 2) - y_step * ((ny - 1) / 2)
    return Transform(origin, (_ZERO, y_step, x_step), (1, ny, nx))


@dataclass(frozen=True)
class AxisRun:
    """Frame positions along one specimen axis. ``first`` is the stage coordinate in µm
    for frame zero. Signed ``spacing`` gives the displacement per frame. A sweep also
    carries its speed in µm/s.
    """

    axis: SpecimenAxis
    first: float
    spacing: float
    count: int
    speed: float | None = None

    def transform(self, frame: "Transform", at: Vec3D) -> "Transform":
        """Stack frames along array axis 0, starting at ``first`` on the scan axis
        and at ``at`` on the other two. The input frame must have length one and
        zero displacement along array axis 0.
        """
        if frame.shape[0] != 1 or frame.steps[0] != _ZERO:
            raise ValueError(f"the frame has no free axis 0 for the scan along '{self.axis}'")
        start = Vec3D(**{axis: self.first if axis == self.axis else getattr(at, axis) for axis in ("z", "y", "x")})
        step = Vec3D(**{axis: self.spacing if axis == self.axis else 0.0 for axis in ("z", "y", "x")})
        return Transform(frame.origin + start, (step, frame.steps[1], frame.steps[2]), (self.count, *frame.shape[1:]))


__all__ = ["AxisRun", "Transform"]
