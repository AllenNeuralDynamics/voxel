"""Ring sizing: the per-slot cost model, and when the writer is allowed to ask for a new size.

The cost model is the budget's only view of what a slot actually consumes, and the "when" is what keeps
a reused ring from being re-validated against a RAM figure it already spent. Both have produced
production bugs, so both are pinned here.
"""

from pathlib import Path

import ome_zarr_writer.writer as writer_module
import pytest
from cloudpathlib import S3Path
from ome_zarr_writer import DirectS3, Local, OMEZarrWriter, ScaleLevel, StagedS3, WriterConfig, WriterSettings
from ome_zarr_writer.sizing import (
    MAX_SLOTS,
    MIN_SLOTS,
    RingBudgetExceededError,
    RingMemoryUnavailableError,
    RingSizingError,
    per_slot_bytes,
    ring_shm_bytes,
    slots_for_budget,
)
from ome_zarr_writer.writer import _levels_that_fit
from vxlib.dtype import Dtype
from vxlib.s3 import S3Store
from vxlib.vector import Transform, UIVec3D, Vec3D


def _cfg(y: int = 64, x: int = 64, z: int = 32, level: ScaleLevel = ScaleLevel.L2) -> WriterConfig:
    return WriterConfig(
        transform=Transform.grid((z, y, x), Vec3D(z=1.0, y=0.5, x=0.5)),
        max_level=level,
    )


# ── Cost model ──────────────────────────────────────────────────────────────────


def test_per_slot_bytes_counts_shm_plus_worker_buffers() -> None:
    """The model is shm (L0 + tail) + the worker's float32 pyramid + its largest cast temporary."""
    shape = UIVec3D(z=8, y=64, x=64)
    level = ScaleLevel.L2
    dtype = Dtype.UINT16

    shm = expected_f32 = 0
    cast_peak = 0
    for lv in level.levels:
        s = lv.scale(shape)
        voxels = s.z * s.y * s.x
        shm += voxels * dtype.itemsize
        if lv != ScaleLevel.L0:
            expected_f32 += voxels * 4
            cast_peak = max(cast_peak, voxels * dtype.itemsize)

    assert per_slot_bytes(shape, level, dtype) == shm + expected_f32 + cast_peak


def test_per_slot_bytes_exceeds_the_shared_memory_it_budgets_for() -> None:
    """The bug this guards: budgeting only the ring under-counts, so slots get over-allocated."""
    shape, level = UIVec3D(z=128, y=2048, x=2048), ScaleLevel.L7
    for dtype, low, high in ((Dtype.UINT16, 1.30, 1.40), (Dtype.UINT8, 1.55, 1.65)):
        ratio = per_slot_bytes(shape, level, dtype) / ring_shm_bytes(1, shape, level, dtype)
        assert low < ratio < high, f"{dtype}: per-slot/shm ratio {ratio:.3f} outside [{low}, {high}]"


def test_per_slot_bytes_scales_with_batch_depth_and_dtype() -> None:
    level = ScaleLevel.L2
    single = per_slot_bytes(UIVec3D(z=8, y=64, x=64), level, Dtype.UINT16)
    assert per_slot_bytes(UIVec3D(z=16, y=64, x=64), level, Dtype.UINT16) == 2 * single
    # uint8 halves the shm and cast terms but not the float32 pyramid, so it is more than half.
    assert single / 2 < per_slot_bytes(UIVec3D(z=8, y=64, x=64), level, Dtype.UINT8) < single


def test_ring_shm_bytes_is_linear_in_slots() -> None:
    shape, level, dtype = UIVec3D(z=8, y=64, x=64), ScaleLevel.L2, Dtype.UINT16
    one = ring_shm_bytes(1, shape, level, dtype)
    assert ring_shm_bytes(4, shape, level, dtype) == 4 * one


def test_slot_bounds_are_sane() -> None:
    assert MIN_SLOTS >= 2, "one slot would serialize collect against flush"
    assert MAX_SLOTS >= MIN_SLOTS


# ── Budget → depth, and the two ways it can fail ────────────────────────────────

_SHAPE, _LEVEL, _DTYPE = UIVec3D(z=8, y=64, x=64), ScaleLevel.L2, Dtype.UINT16
_SLOT = per_slot_bytes(_SHAPE, _LEVEL, _DTYPE)


def test_slots_for_budget_clamps_between_the_bounds() -> None:
    assert slots_for_budget(_SHAPE, _LEVEL, _DTYPE, budget_bytes=_SLOT * MIN_SLOTS) == MIN_SLOTS
    assert slots_for_budget(_SHAPE, _LEVEL, _DTYPE, budget_bytes=_SLOT * 1000) == MAX_SLOTS


def test_budget_too_small_raises_a_deterministic_failure() -> None:
    """Config-is-too-big: same inputs always fail, so the message points at the config."""
    with pytest.raises(RingBudgetExceededError, match="cannot fit"):
        slots_for_budget(_SHAPE, _LEVEL, _DTYPE, budget_bytes=_SLOT * MIN_SLOTS - 1)


def test_machine_too_busy_raises_a_distinct_transient_failure() -> None:
    """Machine-is-busy: the budget allows the ring, but the memory is not there right now."""
    budget = _SLOT * MIN_SLOTS
    with pytest.raises(RingMemoryUnavailableError, match="is free"):
        slots_for_budget(_SHAPE, _LEVEL, _DTYPE, budget_bytes=budget, available_bytes=budget - 1)


def test_the_two_failures_are_separately_catchable() -> None:
    """The point of two types: a caller can retry a busy machine but must not retry a bad config."""
    assert issubclass(RingBudgetExceededError, RingSizingError)
    assert issubclass(RingMemoryUnavailableError, RingSizingError)
    assert not issubclass(RingMemoryUnavailableError, RingBudgetExceededError)
    assert issubclass(RingSizingError, RuntimeError)  # existing `except RuntimeError` handlers still catch


def test_availability_check_is_opt_in() -> None:
    """Callers with no view of free memory (benchmarks, tests) skip the reality check."""
    assert slots_for_budget(_SHAPE, _LEVEL, _DTYPE, budget_bytes=_SLOT * MIN_SLOTS, available_bytes=None) == MIN_SLOTS


def test_label_identifies_the_consumer_in_the_message() -> None:
    """Channels size concurrently, so a bare failure would not say which camera raised it."""
    with pytest.raises(RingBudgetExceededError, match="cam-左: cannot fit"):
        slots_for_budget(_SHAPE, _LEVEL, _DTYPE, budget_bytes=1, label="cam-左")


# ── When the writer asks for a size ─────────────────────────────────────────────


@pytest.mark.slow
def test_a_ring_is_sized_only_when_it_is_allocated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The regression guard: a reused ring must not be re-sized.

    Re-checking a RAM budget on the reuse path once failed a run at its second volume -- the first
    volume's ring was still resident, so the budget it had already spent counted against it, and the
    writer refused a ring it was about to reuse unchanged without allocating a byte.
    """
    calls: list[UIVec3D] = []

    def sized(batch_shape: UIVec3D, *_: object, **__: object) -> int:
        calls.append(batch_shape)
        return MIN_SLOTS

    monkeypatch.setattr(writer_module, "slots_for_budget", sized)
    cfg = _cfg()
    writer = OMEZarrWriter()
    try:
        writer.open_dataset(cfg, Local(target=tmp_path / "v1"), ram_bytes=1)
        writer.close_image()
        writer.open_dataset(cfg, Local(target=tmp_path / "v2"), ram_bytes=1)
        writer.close_image()
        assert len(calls) == 1, "reusing a ring must not size it again"

        wider = _cfg(y=128, x=128)
        writer.open_dataset(wider, Local(target=tmp_path / "v3"), ram_bytes=1)
        writer.close_image()
        assert calls == [cfg.batch_shape, wider.batch_shape], "a geometry change must size the new ring"
    finally:
        writer.release()


def test_a_ring_needs_fixed_slots_or_a_budget_that_fits(tmp_path: Path) -> None:
    """The floor and the budget are enforced at the library boundary."""
    writer = OMEZarrWriter()
    try:
        with pytest.raises(RingSizingError, match="fixed slots or a memory budget"):
            writer.open_dataset(_cfg(), Local(target=tmp_path / "v1"))
        with pytest.raises(RingBudgetExceededError):
            writer.open_dataset(_cfg(), Local(target=tmp_path / "v1"), ram_bytes=1)
    finally:
        writer.release()


@pytest.mark.slow
def test_fixed_slots_set_the_ring_depth(tmp_path: Path) -> None:
    """Callers that pin slots explicitly (benchmarks, examples) get exactly that depth."""
    cfg = _cfg()
    writer = OMEZarrWriter(slots=MIN_SLOTS)
    try:
        writer.open_dataset(cfg, Local(target=tmp_path / "v1"))
        assert writer._ring is not None
        assert len(writer._ring) == MIN_SLOTS
        for i in range(cfg.volume_shape.z):
            with writer.new_frame() as frame:
                frame.fill(i + 1)
        writer.close_image()
    finally:
        writer.release()


@pytest.mark.parametrize("level", list(ScaleLevel))
def test_a_batch_is_whole_shards_at_every_pyramid_depth(level: ScaleLevel) -> None:
    cfg = WriterConfig(transform=Transform.grid((1024, 256, 256), Vec3D(z=1.0, y=0.5, x=0.5)), max_level=level)
    assert cfg.rounded_batch_frames % cfg.shard_shape.z == 0


@pytest.mark.parametrize(
    ("side", "wanted", "levels"),
    [
        (2048, ScaleLevel.L7, ScaleLevel.L7),
        (512, ScaleLevel.L7, ScaleLevel.L5),
        (64, ScaleLevel.L7, ScaleLevel.L2),
        (8, ScaleLevel.L3, ScaleLevel.L0),
        (14192, ScaleLevel.L3, ScaleLevel.L3),
    ],
)
def test_a_small_frame_gets_fewer_levels(side: int, wanted: ScaleLevel, levels: ScaleLevel) -> None:
    assert _levels_that_fit(side, wanted) == levels


def test_the_1_pixel_rule_holds_whatever_the_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(writer_module, "MIN_LEVEL_EDGE_PX", 0)
    assert _levels_that_fit(100, ScaleLevel.L7) == ScaleLevel.L6


@pytest.mark.parametrize(("wanted", "rounded"), [(1, 8), (8, 8), (9, 16), (100, 104)])
def test_the_batch_rounds_up_to_whole_shards(wanted: int, rounded: int) -> None:
    cfg = WriterConfig(
        transform=Transform.grid((256, 256, 256), Vec3D(z=1.0, y=0.5, x=0.5)),
        max_level=ScaleLevel.L3,
        batch_frames=wanted,
    )
    assert cfg.rounded_batch_frames == rounded


# ── Image sizing ────────────────────────────────────────────────────────────────


def _image(z: int, side: int = 64) -> Transform:
    return Transform.grid((z, side, side), Vec3D(z=1.0, y=0.5, x=0.5))


def test_raw_bytes_are_every_pyramid_level_without_compression() -> None:
    """8 frames of 64 x 64 px fill whole chunks at L0 to L2, so nothing is padded: each level's own voxels."""
    cfg = WriterConfig(transform=_image(8), max_level=ScaleLevel.L2)
    assert cfg.raw_bytes == (8 * 64 * 64 + 4 * 32 * 32 + 2 * 16 * 16) * 2


def test_raw_bytes_pad_the_last_chunk_of_frames() -> None:
    """A chunk is 4 frames deep at L0, so the 9th frame takes a whole chunk: 12 frames' room. L1 and L2 hold 4 and 2
    frames, which fill their chunks."""
    cfg = WriterConfig(transform=_image(9), max_level=ScaleLevel.L2)
    assert cfg.raw_bytes == (12 * 64 * 64 + 4 * 32 * 32 + 2 * 16 * 16) * 2


def _staged(tmp_path: Path) -> StagedS3:
    store = S3Store(endpoint="http://127.0.0.1:9", region="us-east-1")
    return StagedS3(target=S3Path("s3://bucket/run"), store=store, scratch=tmp_path / "scratch")


def test_a_local_target_fills_its_disk_with_every_image(tmp_path: Path) -> None:
    settings = WriterSettings(max_level=ScaleLevel.L2, batch_frames=4)
    images = [(_image(8), Dtype.UINT16), (_image(12), Dtype.UINT8)]
    sizing = OMEZarrWriter().sizing_for(Local(target=tmp_path), images, settings, ram_bytes=1 << 30)
    configs = [OMEZarrWriter._config(dtype, transform, settings) for transform, dtype in images]
    assert sizing.raw_bytes == sizing.needed_bytes == sum(cfg.raw_bytes for cfg in configs)


def test_a_direct_object_store_fills_no_disk() -> None:
    store = S3Store(endpoint="http://127.0.0.1:9", region="us-east-1")
    target = DirectS3(target=S3Path("s3://bucket/run"), store=store)
    settings = WriterSettings(max_level=ScaleLevel.L2, batch_frames=4)
    sizing = OMEZarrWriter().sizing_for(target, [(_image(8), Dtype.UINT16)], settings, ram_bytes=1 << 30)
    assert sizing.needed_bytes == 0 < sizing.raw_bytes


def test_staged_scratch_holds_the_ring_and_the_waiting_uploads_of_1_image(tmp_path: Path) -> None:
    """Closing an image waits for its uploads, so the largest image sets the need, not their sum."""
    settings = WriterSettings(max_level=ScaleLevel.L2, batch_frames=4)
    target = _staged(tmp_path)
    small, large = (_image(8), Dtype.UINT16), (_image(8, side=128), Dtype.UINT16)
    sizing = OMEZarrWriter(slots=3).sizing_for(target, [small, large, small], settings, ram_bytes=1 << 30)
    batch = OMEZarrWriter._config(Dtype.UINT16, large[0], settings).batch_raw_bytes
    assert sizing.needed_bytes == (3 + target.tuning.max_pending) * batch


def test_staged_scratch_takes_the_ring_depth_that_the_ram_allows(tmp_path: Path) -> None:
    settings = WriterSettings(max_level=ScaleLevel.L2, batch_frames=4)
    target = _staged(tmp_path)
    cfg = OMEZarrWriter._config(Dtype.UINT16, _image(8), settings)
    slot = per_slot_bytes(cfg.batch_shape, cfg.max_level, cfg.dtype)
    pending = target.tuning.max_pending

    deep = OMEZarrWriter().sizing_for(target, [(_image(8), Dtype.UINT16)], settings, ram_bytes=3 * slot)
    short = OMEZarrWriter().sizing_for(target, [(_image(8), Dtype.UINT16)], settings, ram_bytes=slot)

    assert deep.needed_bytes == (3 + pending) * cfg.batch_raw_bytes
    assert short.needed_bytes == (MIN_SLOTS + pending) * cfg.batch_raw_bytes  # the memory check reports this one
    assert not short.memory_fits


def test_sizing_no_images_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no images"):
        OMEZarrWriter().sizing_for(Local(target=tmp_path), [], WriterSettings(), ram_bytes=1 << 30)
