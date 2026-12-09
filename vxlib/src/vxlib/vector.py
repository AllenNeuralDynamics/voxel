"""Vectors use named components in constructors and serialized mappings. Iteration follows array
order, (y, x) or (z, y, x). Transform maps 3D array indices into physical space."""

import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import product
from typing import Annotated, Any, Literal, NamedTuple, Self, final

import numpy as np
from pydantic import Field, FiniteFloat, GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema

from vxlib.schema import FrozenModel


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _whole(value: object) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)) or (isinstance(value, float) and value.is_integer())


def _schema(parse: Callable[[Any], Any], axes: str, number: CoreSchema) -> CoreSchema:
    """Validate with ``parse``, save with ``to_dict``, and describe as a map with 1 ``number`` per letter of
    ``axes``."""
    shape = core_schema.typed_dict_schema({axis: core_schema.typed_dict_field(number) for axis in axes})
    return core_schema.no_info_plain_validator_function(
        parse,
        serialization=core_schema.plain_serializer_function_ser_schema(lambda v: v.to_dict()),
        json_schema_input_schema=shape,
    )


# === 2D Vectors ===


@dataclass(frozen=True, slots=True, kw_only=True)
class Vec2D:
    """Floating-point coordinates in (y, x) array order."""

    y: float
    x: float

    def __iter__(self) -> Iterator[float]:
        yield self.y
        yield self.x

    def __add__(self, other: Self) -> Self:
        return type(self)(y=self.y + other.y, x=self.x + other.x)

    def __sub__(self, other: Self) -> Self:
        return type(self)(y=self.y - other.y, x=self.x - other.x)

    def __mul__(self, scalar: float) -> Self:
        return type(self)(y=self.y * scalar, x=self.x * scalar)

    def __truediv__(self, scalar: float) -> Self:
        return type(self)(y=self.y / scalar, x=self.x / scalar)

    def __floordiv__(self, scalar: float) -> Self:
        return type(self)(y=self.y // scalar, x=self.x // scalar)

    def __neg__(self) -> Self:
        return type(self)(y=-self.y, x=-self.x)

    @classmethod
    def parse(cls, v: object) -> Self:
        """Parse from a map of finite numbers with exactly the keys x, y."""
        if isinstance(v, cls):
            return v
        if isinstance(v, Mapping) and set(v) == {"y", "x"} and all(map(_finite, v.values())):
            return cls(y=float(v["y"]), x=float(v["x"]))
        raise ValueError(f"Expected a map with keys x, y for {cls.__name__}, got {v!r}")

    def to_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y}

    def to_int(self) -> "IVec2D":
        """Convert to integer vector (truncates toward zero)."""
        return IVec2D(y=int(self.y), x=int(self.x))

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _schema(cls.parse, "xy", core_schema.float_schema(allow_inf_nan=False))


@dataclass(frozen=True, slots=True, kw_only=True)
class IVec2D:
    """Integer coordinates in (y, x) array order."""

    y: int
    x: int

    def __iter__(self) -> Iterator[int]:
        yield self.y
        yield self.x

    def __add__(self, other: Self) -> Self:
        return type(self)(y=self.y + other.y, x=self.x + other.x)

    def __sub__(self, other: Self) -> Self:
        return type(self)(y=self.y - other.y, x=self.x - other.x)

    def __mul__(self, scalar: int) -> Self:
        return type(self)(y=self.y * scalar, x=self.x * scalar)

    def __floordiv__(self, scalar: int) -> Self:
        return type(self)(y=self.y // scalar, x=self.x // scalar)

    def __neg__(self) -> Self:
        return type(self)(y=-self.y, x=-self.x)

    @classmethod
    def parse(cls, v: object) -> Self:
        """Parse from a map of whole numbers with exactly the keys x, y."""
        if isinstance(v, cls):
            return v
        if isinstance(v, Mapping) and set(v) == {"y", "x"} and all(map(_whole, v.values())):
            return cls(y=int(v["y"]), x=int(v["x"]))
        raise ValueError(f"Expected a map with keys x, y for {cls.__name__}, got {v!r}")

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y}

    def to_float(self) -> Vec2D:
        return Vec2D(y=float(self.y), x=float(self.x))

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _schema(cls.parse, "xy", core_schema.int_schema())


# === 3D Vectors ===


@dataclass(frozen=True, slots=True, kw_only=True)
class Vec3D:
    """Floating-point coordinates in (z, y, x) array order."""

    z: float
    y: float
    x: float

    def __iter__(self) -> Iterator[float]:
        yield self.z
        yield self.y
        yield self.x

    def __add__(self, other: Self) -> Self:
        return type(self)(z=self.z + other.z, y=self.y + other.y, x=self.x + other.x)

    def __sub__(self, other: Self) -> Self:
        return type(self)(z=self.z - other.z, y=self.y - other.y, x=self.x - other.x)

    def __mul__(self, scalar: float) -> Self:
        return type(self)(z=self.z * scalar, y=self.y * scalar, x=self.x * scalar)

    def __truediv__(self, scalar: float) -> Self:
        return type(self)(z=self.z / scalar, y=self.y / scalar, x=self.x / scalar)

    def __floordiv__(self, scalar: float) -> Self:
        return type(self)(z=self.z // scalar, y=self.y // scalar, x=self.x // scalar)

    def __neg__(self) -> Self:
        return type(self)(z=-self.z, y=-self.y, x=-self.x)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(z={self.z}, y={self.y}, x={self.x})"

    def dot(self, other: Self) -> float:
        return self.z * other.z + self.y * other.y + self.x * other.x

    def cross(self, other: Self) -> Self:
        """The cross product with ``other``, in x, y, z handedness."""
        return type(self)(
            x=self.y * other.z - self.z * other.y,
            y=self.z * other.x - self.x * other.z,
            z=self.x * other.y - self.y * other.x,
        )

    def length(self) -> float:
        return math.sqrt(self.dot(self))

    @classmethod
    def parse(cls, v: object) -> Self:
        """Parse from a map of finite numbers with exactly the keys x, y, z."""
        if isinstance(v, cls):
            return v
        if isinstance(v, Mapping) and set(v) == {"z", "y", "x"} and all(map(_finite, v.values())):
            return cls(z=float(v["z"]), y=float(v["y"]), x=float(v["x"]))
        raise ValueError(f"Expected a map with keys x, y, z for {cls.__name__}, got {v!r}")

    def to_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "z": self.z}

    def to_int(self) -> "IVec3D":
        """Convert to integer vector (truncates toward zero)."""
        return IVec3D(z=int(self.z), y=int(self.y), x=int(self.x))

    @property
    def xy(self) -> Vec2D:
        return Vec2D(y=self.y, x=self.x)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _schema(cls.parse, "xyz", core_schema.float_schema(allow_inf_nan=False))


@dataclass(frozen=True, slots=True, kw_only=True)
class IVec3D:
    """Integer coordinates in (z, y, x) array order."""

    z: int
    y: int
    x: int

    def __iter__(self) -> Iterator[int]:
        yield self.z
        yield self.y
        yield self.x

    def __add__(self, other: Self) -> Self:
        return type(self)(z=self.z + other.z, y=self.y + other.y, x=self.x + other.x)

    def __sub__(self, other: Self) -> Self:
        return type(self)(z=self.z - other.z, y=self.y - other.y, x=self.x - other.x)

    def __mul__(self, scalar: int) -> Self:
        return type(self)(z=self.z * scalar, y=self.y * scalar, x=self.x * scalar)

    def __floordiv__(self, scalar: int) -> Self:
        return type(self)(z=self.z // scalar, y=self.y // scalar, x=self.x // scalar)

    def __neg__(self) -> Self:
        return type(self)(z=-self.z, y=-self.y, x=-self.x)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(z={self.z}, y={self.y}, x={self.x})"

    @classmethod
    def parse(cls, v: object) -> Self:
        """Parse from a map of whole numbers with exactly the keys x, y, z."""
        if isinstance(v, cls):
            return v
        if isinstance(v, Mapping) and set(v) == {"z", "y", "x"} and all(map(_whole, v.values())):
            return cls(z=int(v["z"]), y=int(v["y"]), x=int(v["x"]))
        raise ValueError(f"Expected a map with keys x, y, z for {cls.__name__}, got {v!r}")

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "z": self.z}

    def to_float(self) -> Vec3D:
        return Vec3D(z=float(self.z), y=float(self.y), x=float(self.x))

    @property
    def xy(self) -> IVec2D:
        return IVec2D(y=self.y, x=self.x)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _schema(cls.parse, "xyz", core_schema.int_schema())


# === Positive-validated variants ===


def _check_non_negative_2d(name: str, y: float, x: float) -> None:
    if y < 0 or x < 0:
        raise ValueError(f"{name}: all components must be non-negative, got y={y}, x={x}")


def _check_non_negative_3d(name: str, z: float, y: float, x: float) -> None:
    if z < 0 or y < 0 or x < 0:
        raise ValueError(f"{name}: all components must be non-negative, got z={z}, y={y}, x={x}")


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class UVec2D(Vec2D):
    """Non-negative float 2D vector. All components must be >= 0."""

    def __post_init__(self):
        _check_non_negative_2d(type(self).__name__, self.y, self.x)


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class UIVec2D(IVec2D):
    """Non-negative (unsigned) integer 2D vector. All components must be >= 0."""

    def __post_init__(self):
        _check_non_negative_2d(type(self).__name__, self.y, self.x)


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class UVec3D(Vec3D):
    """Non-negative float 3D vector. All components must be >= 0."""

    def __post_init__(self):
        _check_non_negative_3d(type(self).__name__, self.z, self.y, self.x)


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class UIVec3D(IVec3D):
    """Non-negative (unsigned) integer 3D vector. All components must be >= 0."""

    def __post_init__(self):
        _check_non_negative_3d(type(self).__name__, self.z, self.y, self.x)


# === Span ===


class Span(NamedTuple):
    """2 numbers in the order they were given, saved as a pair such as ``[0, 5]``. ``low`` and ``high`` ignore it."""

    a: Annotated[float, Field(allow_inf_nan=False)]
    b: Annotated[float, Field(allow_inf_nan=False)]

    @property
    def low(self) -> float:
        return min(self.a, self.b)

    @property
    def high(self) -> float:
        return max(self.a, self.b)

    @property
    def length(self) -> float:
        return self.high - self.low

    @property
    def middle(self) -> float:
        return (self.a + self.b) / 2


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
    def matrix(self) -> np.ndarray:
        """The same as a 4 by 4 affine matrix, the form BigStitcher and OME-Zarr use. Its rows are z, y, x, then
        [0, 0, 0, 1]; its columns are the 3 steps, then the origin."""
        matrix = np.eye(4)
        matrix[:3, :] = np.column_stack([list(v) for v in (*self.steps, self.origin)])
        return matrix
