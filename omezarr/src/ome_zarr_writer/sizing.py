"""Estimate shared-memory and worker allocations before creating a batch ring."""

from vxlib.imaging import Dtype
from vxlib.vector import UIVec3D

from .dataset import ScaleLevel

# Ring depth: at least 2, so collect overlaps downsample/flush; capped because coordination and cache
# pressure outweigh the gains beyond it.
MIN_SLOTS = 2
MAX_SLOTS = 4


class RingSizingError(RuntimeError):
    """The writer could not allocate a ring depth under the requested sizing policy."""


class RingBudgetExceededError(RingSizingError):
    """The caller's RAM budget cannot fit the minimum ring for this geometry."""


class RingMemoryUnavailableError(RingSizingError):
    """The budget fits the ring but currently available RAM cannot back the selected depth."""


_F32_ITEMSIZE = 4  # pyramids_3d_numba reduces into float32 regardless of the store dtype


def _voxels(shape: UIVec3D) -> int:
    return shape.z * shape.y * shape.x


def per_slot_bytes(batch_shape: UIVec3D, max_level: ScaleLevel, dtype: Dtype) -> int:
    """Estimated RAM per slot, including all shared levels and the worker's temporary buffers.
    The reduced float32 levels coexist. Only the largest single-level output cast is charged."""
    shm = 0
    worker_pyramid = 0
    worker_cast = 0
    for level in max_level.levels:
        voxels = _voxels(level.scale(batch_shape))
        shm += voxels * dtype.itemsize
        if level != ScaleLevel.L0:
            worker_pyramid += voxels * _F32_ITEMSIZE
            worker_cast = max(worker_cast, voxels * dtype.itemsize)  # one level at a time; L1 is largest
    return shm + worker_pyramid + worker_cast


def ring_shm_bytes(slots: int, batch_shape: UIVec3D, max_level: ScaleLevel, dtype: Dtype) -> int:
    """Resident shared memory a ring of ``slots`` holds — the part that stays allocated between volumes.

    Smaller than ``slots * per_slot_bytes(...)``, which also counts the workers' transient buffers.
    """
    per_slot_shm = sum(_voxels(level.scale(batch_shape)) * dtype.itemsize for level in max_level.levels)
    return slots * per_slot_shm


def slots_for_budget(
    batch_shape: UIVec3D,
    max_level: ScaleLevel,
    dtype: Dtype,
    *,
    budget_bytes: int,
    available_bytes: int | None = None,
    label: str = "",
) -> int:
    """Choose the deepest allowed ring within the budget. Raise RingBudgetExceededError if the minimum
    ring cannot fit. When available_bytes is supplied, raise RingMemoryUnavailableError if available
    memory falls short of the selected depth."""
    prefix = f"{label}: " if label else ""
    slot_bytes = per_slot_bytes(batch_shape, max_level, dtype)
    max_slots = budget_bytes // slot_bytes if slot_bytes else 0
    if max_slots < MIN_SLOTS:
        raise RingBudgetExceededError(
            f"{prefix}cannot fit {MIN_SLOTS} batch slots ({slot_bytes:,} B/slot, {budget_bytes:,} B budget). "
            f"Reduce batch_frames, shard_frame_chunks, max_level, target_shard_gb, or the frame size; "
            f"or raise the budget."
        )
    slots = min(max_slots, MAX_SLOTS)
    needed = slots * slot_bytes
    if available_bytes is not None and available_bytes < needed:
        raise RingMemoryUnavailableError(
            f"{prefix}{slots} batch slots need {needed:,} B but only {available_bytes:,} B is free. "
            f"Another process is using this machine's memory."
        )
    return slots
