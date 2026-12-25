"""Image pixel types, frame ranges and physical coordinates."""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from importlib import import_module
from itertools import product
from typing import TYPE_CHECKING, Literal, Self

from pydantic import Field, FiniteFloat, model_validator

from vxlib.schema import FrozenModel
from vxlib.vector import Span, Vec3D

if TYPE_CHECKING:
    from types import ModuleType

    import numpy as np


def _numpy() -> "ModuleType":
    try:
        return import_module("numpy")
    except ImportError as error:
        raise ImportError("Pixel dtypes and transform matrices require vxlib[numeric]") from error


class Dtype(StrEnum):
    """Supported image and array element types."""

    UINT8 = "uint8"
    UINT16 = "uint16"

    def __str__(self) -> str:
        return self.name.lower()

    def __repr__(self) -> str:
        return self.name.lower()

    @property
    def dtype(self) -> "np.dtype":
        return _numpy().dtype(self.value)

    @property
    def itemsize(self) -> int:
        return self.dtype.itemsize

    @property
    def maximum(self) -> int:
        return _numpy().iinfo(self.value).max

    def calc_nbytes(self, shape: Iterable[int]) -> int:
        return self.itemsize * math.prod(shape)


class FrameRange(FrozenModel):
    """The frames from ``first`` to ``last`` of an image, both included."""

    first: int = Field(ge=0)
    last: int = Field(ge=0)

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        if self.last < self.first:
            raise ValueError(f"last ({self.last}) must not come before first ({self.first})")
        return self

    @property
    def count(self) -> int:
        return self.last - self.first + 1


class StagePosition(FrozenModel):
    """Best-known XYZ position in micrometers when a source frame was first observed."""

    x: FiniteFloat
    y: FiniteFloat
    z: FiniteFloat


@dataclass(frozen=True)
class Transform:
    """Map 3D array indices to element centers in physical space.

    ``origin`` is the center of element [0, 0, 0]. Each step vector gives the physical
    displacement for one index along that array axis. A step can point along any
    spatial axis or contribute to several, as in a tilted camera frame.
    """

    origin: Vec3D
    steps: tuple[Vec3D, Vec3D, Vec3D]
    shape: tuple[int, int, int]

    @classmethod
    def grid(cls, shape: tuple[int, int, int], step: Vec3D, origin: Vec3D | None = None) -> Self:
        """Construct an axis-aligned grid in (z, y, x) array order. Each signed step
        sets the spacing and direction along its axis.
        """
        zero = Vec3D(z=0.0, y=0.0, x=0.0)
        steps = (Vec3D(z=step.z, y=0.0, x=0.0), Vec3D(z=0.0, y=step.y, x=0.0), Vec3D(z=0.0, y=0.0, x=step.x))
        return cls(origin if origin is not None else zero, steps, shape)

    def position(self, index: Sequence[float]) -> Vec3D:
        """Locate an array index in physical space. Fractional indices interpolate between element centers."""
        position = self.origin
        for i, step in zip(index, self.steps, strict=True):
            position = position + step * i
        return position

    def bounds(self) -> dict[Literal["z", "y", "x"], Span]:
        """Return axis-aligned physical extents including the half-element margin around the outermost centers."""
        corners = [self.position(c) for c in product(*((-0.5, size - 0.5) for size in self.shape))]
        return {
            axis: Span(min(getattr(c, axis) for c in corners), max(getattr(c, axis) for c in corners))
            for axis in ("z", "y", "x")
        }

    @property
    def matrix(self) -> "np.ndarray":
        """The same as a 4 by 4 affine matrix, the form BigStitcher and OME-Zarr use. Its rows are z, y, x, then
        [0, 0, 0, 1]; its columns are the 3 steps, then the origin."""
        np = _numpy()
        matrix = np.eye(4)
        matrix[:3, :] = np.column_stack([list(v) for v in (*self.steps, self.origin)])
        return matrix


__all__ = ["Dtype", "FrameRange", "StagePosition", "Transform"]
