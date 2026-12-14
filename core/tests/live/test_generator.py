"""Tests for raw overview and viewport generation."""

import asyncio
from collections.abc import Callable

import numpy as np
from vxl_core.live import LiveFrame, LiveGenerator, LiveLayer, LiveViewport
from vxlib.imaging.writer import FrameLease


def _frame(w: int = 2000, h: int = 1600) -> np.ndarray:
    rng = np.random.default_rng(0)
    return rng.integers(0, 65535, size=(h, w), dtype=np.uint16)


def _discard(_frame: LiveFrame) -> None:
    pass


def _gen(sink: Callable[[LiveFrame], None] = _discard, **kwargs) -> LiveGenerator:
    kwargs.setdefault("device_id", "camera")
    return LiveGenerator(sink=sink, **kwargs)


def test_expanded_grows_and_clamps() -> None:
    ex = LiveViewport(x=0.4, y=0.4, w=0.2, h=0.2).expanded(0.25)
    assert ex.w > 0.2
    assert ex.h > 0.2
    assert ex.w <= 1.0
    assert ex.h <= 1.0
    assert ex.x >= 0.0
    assert ex.x + ex.w <= 1.0 + 1e-9
    assert LiveViewport().expanded(0.25).w == 1.0  # a full viewport stays full


async def test_no_viewport_frame_at_full_viewport() -> None:
    captured: list[LiveFrame] = []
    gen = _gen(sink=captured.append)
    try:
        gen.submit_frame(_frame(), 1)
        assert gen._viewport_task is None
        assert gen._overview_future is not None
        await gen._overview_future
    finally:
        gen.close()

    assert all(frame.header.layer is not LiveLayer.VIEWPORT for frame in captured)


async def test_a_zoomed_frame_gives_an_overview_and_an_overscanned_viewport_of_the_same_capture() -> None:
    captured: list[LiveFrame] = []
    released: list[bool] = []
    gen = _gen(
        sink=captured.append,
        device_id="camera-1",
        target_width=204,
        viewport=LiveViewport(x=0.25, y=0.25, w=0.5, h=0.5),
    )
    try:
        gen.submit_frame(FrameLease(_frame(), lambda: released.append(True)), 42)
        assert gen._overview_future is not None
        assert gen._viewport_task is not None
        await gen._overview_future
        await gen._viewport_task
    finally:
        gen.close()

    assert released == [True]
    by_layer = {source.header.layer: source for source in captured}
    overview = by_layer[LiveLayer.OVERVIEW]
    viewport = by_layer[LiveLayer.VIEWPORT]
    assert overview.header.camera_id == viewport.header.camera_id == "camera-1"
    assert overview.header.source_stream_id == viewport.header.source_stream_id
    assert overview.header.frame_idx == viewport.header.frame_idx == 42
    assert overview.header.width == 204
    assert overview.header.source_rect_px.model_dump() == {"x": 0, "y": 0, "width": 2000, "height": 1600}
    assert viewport.header.source_rect_px.width > 1000
    assert viewport.decode().shape == (viewport.header.height, viewport.header.width)


async def test_reset_stream_changes_capture_identity() -> None:
    captured: list[LiveFrame] = []
    gen = _gen(sink=captured.append, device_id="camera-1")
    try:
        gen.submit_frame(_frame(w=32, h=24), 0)
        assert gen._overview_future is not None
        await gen._overview_future
        await asyncio.sleep(0)  # allow the future's publish callback to run
        first = captured[-1]
        source_stream_id = gen.reset_stream()
        gen.submit_frame(_frame(w=32, h=24), 0)
        assert gen._overview_future is not None
        await gen._overview_future
        await asyncio.sleep(0)
        second = captured[-1]
    finally:
        gen.close()

    assert first.header.source_stream_id != second.header.source_stream_id == source_stream_id
