"""An area camera: the device that reads out a rectangle of its sensor, and the controller that runs it."""

import asyncio
import logging
import shutil
import time
from abc import abstractmethod
from collections.abc import Mapping
from contextlib import suppress
from pathlib import PurePosixPath
from typing import Literal, cast

import numpy as np
from ome_zarr_writer import Local, OMEZarrWriter, StagedS3, Storage, WriterSettings
from pydantic import BaseModel, Field, JsonValue
from rigup.interface import StreamTier, action, choice, fact, failsafe, integer, number, query, stream
from vxl_core.acquisition import AcquisitionIssueCode
from vxl_core.devices.base import DeviceType
from vxl_core.devices.camera.base import (
    BINNING_OPTIONS,
    PIXEL_FMT_TO_DTYPE,
    PIXEL_FMT_TO_VALID_BITS,
    Camera,
    CameraController,
    CameraMode,
    CameraSensor,
    CameraSizing,
    CaptureState,
    CaptureStatus,
    ImageSpec,
    IntRange,
    PixelFormat,
    StreamInfo,
    TriggerMode,
    TriggerPolarity,
    describe_image_location,
    resolve_storage,
)
from vxl_core.live import LiveFrame, LiveGenerator, LiveLayer, LiveViewport, ValidBits
from vxl_core.machine import Machine
from vxl_core.storage import ImageLocation, StorageSpec
from vxlib.dtype import Dtype
from vxlib.imaging.writer import FrameLease, FrameRange, ImageWriter, WhenFull, WriterProgress
from vxlib.issues import Failure
from vxlib.schema import FrozenModel
from vxlib.vector import IVec2D, Transform, Vec2D

log = logging.getLogger(__name__)


class ROIGrid(BaseModel):
    """Hardware constraints for sensor ROI, one range per axis.

    Each axis describes valid sizes (width/height) with min, max, and step.
    Offset constraints are derived: min=0, max=axis.max - snapped_size, same step.
    """

    h: IntRange  # horizontal: valid widths
    v: IntRange  # vertical: valid heights


def _snap(value: int, r: IntRange) -> int:
    value = max(r.min, min(value, r.max))
    remainder = (value - r.min) % r.step
    if remainder != 0:
        value = value - remainder if remainder < r.step / 2 else value + (r.step - remainder)
    return min(value, r.max)


class AreaROI(FrozenModel):
    """The region of an area camera's sensor that is read out."""

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    w: int = Field(gt=0)
    h: int = Field(gt=0)

    def snap(self, grid: ROIGrid) -> "AreaROI":
        """Return a new region clamped and aligned to the given grid.

        Snaps size first, then derives offset bounds from the snapped size.
        """
        w = _snap(self.w, grid.h)
        h = _snap(self.h, grid.v)
        x = _snap(self.x, IntRange(min=0, max=grid.h.max - w, step=grid.h.step))
        y = _snap(self.y, IntRange(min=0, max=grid.v.max - h, step=grid.v.step))
        return AreaROI(x=x, y=y, w=w, h=h)


class AreaCameraController(CameraController["AreaCamera"], streaming={"fast": 0.5}):
    """Runs an area camera: its preview, and the images it writes through ``writer``. A kind of camera that writes
    another format sets its own ``writer`` in a subclass."""

    writer: type[ImageWriter[WriterSettings, Storage]] = OMEZarrWriter

    def __init__(
        self,
        device: "AreaCamera",
        *,
        streaming: Mapping[StreamTier, float] | None = None,
        machine: Machine | None = None,
    ):
        super().__init__(device, streaming=streaming, machine=machine)
        self._mode = CameraMode.IDLE
        self._preview_task: asyncio.Task | None = None
        self._frame_idx = 0
        self._live = LiveGenerator(sink=self._on_live_frame, device_id=device.id)
        self._writer: ImageWriter[WriterSettings, Storage] | None = None
        self._task: asyncio.Task[None] | None = None
        self._task_kind: Literal["batch", "close"] | None = None
        self._batch = 0
        self._publish_tasks: dict[LiveLayer, asyncio.Task[None]] = {}
        self._ram = self._machine.ram
        self._ram.reserve(self.device.id, weight=1.0)

    async def close(self) -> None:
        # A grab stops the camera as it ends; an image close is left to finish, since it still writes.
        batch = self._task if self._task_kind == "batch" else None
        grabs = [task for task in (self._preview_task, batch) if task is not None and not task.done()]
        for task in grabs:
            task.cancel()
        await asyncio.gather(*grabs, return_exceptions=True)
        self._publish_fn = None
        self._live.close()
        for task in self._publish_tasks.values():
            task.cancel()
        self._publish_tasks.clear()
        if self._writer is not None:  # free the writer's buffers (its workers and shared memory)
            await self._run(self._writer.release)
            self._writer = None
        self._ram.release(self.device.id)
        await super().close()

    @query()
    def ram_budget_bytes(self) -> int:
        """Return this camera's current share of the host RAM budget."""
        return self._ram.reserved(self.device.id)

    @property
    @stream(label="Camera Mode")
    def mode(self) -> CameraMode:
        return self._mode

    @property
    @stream("fast")
    def progress(self) -> WriterProgress:
        """How far the open image is: frames collected into memory, flushed to storage, and dropped."""
        return self._writer.progress if self._writer else WriterProgress()

    @query()
    async def write_sizing(
        self, storage: StorageSpec, images: list[ImageSpec], settings: WriterSettings
    ) -> CameraSizing:
        """What writing ``images`` 1 after another into ``storage`` with ``settings`` takes, within this camera's
        share of the host RAM, and the free space of the disk they fill: the storage root's, or the scratch folder's
        when they are staged. Raise ``ValueError`` when ``images`` is empty."""
        if not images:
            raise ValueError("no images to size")
        own = cast("PixelFormat", await self._run(lambda: str(self.device.pixel_format)))
        writer = self._writer if self._writer is not None else self.writer()

        def _size() -> CameraSizing:
            target = resolve_storage(self._machine, storage)
            pairs = [(image.transform, PIXEL_FMT_TO_DTYPE[image.pixel_format or own]) for image in images]
            sizing = writer.sizing_for(target, pairs, settings, self.ram_budget_bytes())
            match target:
                case StagedS3():
                    disk = target.scratch
                case Local():
                    disk = target.target
                case _:
                    disk = None
            measured = disk
            while measured is not None and not measured.exists():  # a folder not made yet is on its parent's disk
                measured = measured.parent
            return CameraSizing(
                **sizing.model_dump(),
                host=self._machine.hostname(),
                disk=None if disk is None else str(disk),
                free_bytes=-1 if measured is None else shutil.disk_usage(measured).free,
            )

        return await self._run(_size)

    @query()
    def batch_frames(self) -> int:
        """The frames in 1 batch of the open image's writer. Raise when no image is open."""
        return self._writer_or_fail().batch_frames

    @query()
    def dropped(self) -> list[FrameRange]:
        """The frames of the open image that the writer dropped because every buffer was busy."""
        return self._writer.dropped if self._writer else []

    def _on_live_frame(self, frame: LiveFrame) -> None:
        task = self._publish_tasks.get(frame.header.layer)
        if task is not None and not task.done():
            self._live.health.record_publish_drop()  # Gate 2 drop: prior publish still in flight
            return
        self._live.health.record_publish()
        self._publish_tasks[frame.header.layer] = asyncio.create_task(self._publish_live(frame))

    async def _publish_live(self, frame: LiveFrame) -> None:
        topic = "live" if frame.header.layer is LiveLayer.OVERVIEW else "live_viewport"
        with suppress(RuntimeError):
            await self.publish(topic, frame.pack())

    @action()
    async def update_live_viewport(self, viewport: LiveViewport):
        task = self._live.set_viewport(
            viewport,
            regenerate=self._mode is CameraMode.IDLE,
        )
        await task if task is not None else None

    @action()
    async def reset_live_stream(self) -> str:
        """Discard pending preview work and return the new source-stream identity."""
        return self._live.reset_stream()

    @action()
    async def start_preview(
        self,
        trigger_mode: TriggerMode = TriggerMode.ON,
        trigger_polarity: TriggerPolarity = TriggerPolarity.RISING_EDGE,
    ) -> str:
        """Start preview mode. Returns topic name where frames will be published."""
        if self._mode != CameraMode.IDLE:
            raise RuntimeError(f"Cannot start preview: camera in {self._mode} mode")

        await self._run(
            lambda: self.device.start(frame_count=None, trigger_mode=trigger_mode, trigger_polarity=trigger_polarity)
        )

        self._mode = CameraMode.PREVIEW
        self._frame_idx = 0
        self._live.reset_stream()
        self._preview_task = asyncio.create_task(self._preview_loop())

        return "live"

    def _valid_bits(self) -> ValidBits:
        return PIXEL_FMT_TO_VALID_BITS[cast("PixelFormat", str(self.device.pixel_format))]

    async def _preview_loop(self) -> None:
        """Grab frames for the live view while the mode is PREVIEW. On every way out, stop the camera, free its
        buffer and go back to IDLE."""
        try:
            while self._mode == CameraMode.PREVIEW:
                frame, valid_bits = await self._run(lambda: (self.device.grab_frame_owned(), self._valid_bits()))
                if self._mode != CameraMode.PREVIEW:
                    break
                self._live.submit_frame(frame, idx=self._frame_idx, valid_bits=valid_bits)
                self._frame_idx += 1
        except asyncio.CancelledError:
            pass
        except Exception:
            self.log.exception("Preview loop error")
        finally:
            if self._mode == CameraMode.PREVIEW:
                self._mode = CameraMode.IDLE
            await self._run(self.device.stop)
            await self._run(self.device.free_buffer)

    @failsafe()
    async def stop_preview(self) -> None:
        if self._preview_task is None or self._preview_task.done():  # none ran, or it ended on an error
            self._preview_task = None
            return
        self._mode = CameraMode.IDLE
        await self._preview_task  # the loop stops the camera as it ends
        self._preview_task = None
        self._live.cancel_pending()

    @action()
    async def open_image(
        self,
        *,
        storage: StorageSpec,
        subpath: PurePosixPath,
        transform: Transform,
        settings: WriterSettings,
        when_full: WhenFull = "wait",
        attributes: dict[str, JsonValue] | None = None,
    ) -> ImageLocation:
        """Prepare the camera and its writer for 1 image, and give the image's location while it is written.

        ``storage`` is where the acquisition writes and ``subpath`` the image's place under it; this computer
        resolves them. ``transform`` gives the image's frame count and where each pixel sits; its frames must have
        the size the camera reads now. ``settings`` are the writer's own. ``when_full`` is what a batch of the
        writer does when every buffer is busy: wait, or drop its frames. ``attributes`` go into the image's own
        metadata, each under its key. Batches start with :meth:`begin_batch`.
        """
        if self._mode != CameraMode.IDLE:  # an image already open, or a preview → the mode is not IDLE
            raise RuntimeError(f"Cannot open an image: camera in {self._mode} mode")

        self._mode = CameraMode.ACQUISITION
        self._frame_idx = 0
        self._live.reset_stream()
        self._live.health.reset()  # count this image's frames, not the preview's before it
        self._task = None
        self._task_kind = None
        try:
            # Allocate the camera's buffers now, after its region is set, so every batch starts fast.
            started = time.perf_counter()
            await self._run(self.device.allocate_buffer)
            log.info("allocate_buffer for %s took %.1fs", self.device.id, time.perf_counter() - started)

            target = resolve_storage(self._machine, storage, subpath)
            size, dtype = await self._run(lambda: (self.device.frame_size_px, self.device.pixel_type))
            if self._writer is None:
                self._writer = self.writer()
            started = time.perf_counter()
            written = await self._run(
                lambda: self._writer_or_fail().open_image(
                    target, size, dtype, transform, settings, self.ram_budget_bytes(), when_full, attributes
                )
            )
            log.info(
                "Image opened for %s at %s in %.1fs", self.device.id, written.target, time.perf_counter() - started
            )
        except BaseException:
            await self._run(self.device.free_buffer)
            self._mode = CameraMode.IDLE
            raise
        return describe_image_location(self._machine, storage, written.target)

    def _writer_or_fail(self) -> ImageWriter[WriterSettings, Storage]:
        if self._writer is None:
            raise RuntimeError("No image open. Call open_image() first.")
        return self._writer

    @action()
    async def close_image(self) -> int:
        """Write what is left of the image and close it in the background, then disarm the camera. Returns at
        once, with the close's number in :attr:`capture`; follow it until ``CLOSED``. Writing what is left can take a
        while, so it runs off the call."""
        if self._task is not None and not self._task.done():
            raise RuntimeError("Capture task already in progress.")
        self._task = asyncio.create_task(self._close_image())
        self._task_kind = "close"
        self._batch += 1
        return self._batch

    async def _close_image(self) -> None:
        """Write what is left of the image and close it, then reset the camera to a reusable IDLE state.

        The camera is always reset, even when closing the image raises. A failed writer stays held but unusable
        until the preview releases its frames; the next image or :meth:`release_writer` then replaces it.
        """
        self._live.cancel_pending()
        try:
            if self._writer is not None:
                await self._run(self._writer.close_image)  # write what is left; keep the buffers for reuse
        finally:
            await self._run(self.device.free_buffer)
            self._mode = CameraMode.IDLE
        log.info("Image closed for %s", self.device.id)
        # Live health for the image: how many frames got an overview vs were dropped (best-effort),
        # overview gen-time, and publish drops. overview_busy_drops climbing means gen can't hold 6fps.
        health = self._live.health.snapshot()
        log.info(
            "Live health %s: frames=%d overview_gen=%d overview_busy_drops=%d "
            "gen_ms(avg=%.1f max=%.1f) | publish_sent=%d publish_busy_drops=%d",
            self.device.id,
            health.frames,
            health.overviews_generated,
            health.overview_busy_drops,
            health.generation_ms_average,
            health.generation_ms_max,
            health.publish_sent,
            health.publish_busy_drops,
        )

    @action()
    async def release_writer(self) -> None:
        """Free the writer's buffers (its worker processes and shared memory) while keeping the controller alive
        for the preview and the next acquisition, which allocates them again.

        The buffers are otherwise held from the first ``open_image`` until ``close``; releasing them here
        (e.g. once an acquisition run ends) avoids holding ~hundreds of GB resident while idle. Raises
        :class:`RuntimeError` while a capture task is still active — freeing a ring mid-flush would corrupt in-flight
        writes.
        """
        if self._task is not None and not self._task.done():
            raise RuntimeError("Cannot release writer while a capture task is in progress.")
        if self._writer is not None:
            self._live.cancel_pending()
            self._live.clear_frame()
            await self._run(self._writer.release)
            self._writer = None
            log.info("Writer ring released for %s", self.device.id)

    @property
    @stream("fast")
    def ready_for_batch(self) -> bool:
        """Whether the writer has at least one free slot to accept the next batch.

        True when no image is open, or when at least one buffer
        is IDLE.
        """
        return self._writer is None or self._writer.ready_for_batch

    @action()
    async def begin_batch(
        self,
        num_frames: int,
        trigger_mode: TriggerMode = TriggerMode.ON,
        trigger_polarity: TriggerPolarity = TriggerPolarity.RISING_EDGE,
    ) -> int:
        """Arm the trigger for ``num_frames`` frames and start grabbing them in the background, and give back the
        batch's number in :attr:`capture`.

        Waits for a free writer slot, then arms the camera before returning — so the caller can start
        the AO/triggers as soon as this resolves. Follow :attr:`capture` for completion; frame and
        pipeline progress stream via ``progress``. Must call ``open_image`` first.
        """
        if self._writer is None:
            raise RuntimeError("No image open. Call open_image() first.")
        if self._mode != CameraMode.ACQUISITION:
            raise RuntimeError(f"Cannot capture batch: camera in {self._mode} mode")
        if self._task is not None and not self._task.done():
            raise RuntimeError("Capture task already in progress.")
        writer = self._writer
        while True:  # wait for a free ring slot before arming (a prior batch may still be flushing)
            if writer.ready_for_batch:
                break
            await asyncio.sleep(0.005)
        await self._run(
            lambda: self.device.start(
                frame_count=num_frames, trigger_mode=trigger_mode, trigger_polarity=trigger_polarity
            )
        )
        self._task = asyncio.create_task(self._collect_batch(num_frames, writer))
        self._task_kind = "batch"
        self._batch += 1
        return self._batch

    async def _collect_batch(self, num_frames: int, writer: ImageWriter[WriterSettings, Storage]) -> None:
        """Grab ``num_frames`` frames into the writer, then stop the camera, also when the batch fails or is
        cancelled."""
        try:
            valid_bits = await self._run(self._valid_bits)
            for _ in range(num_frames):
                frame = await self._capture_into_writer(writer)
                if frame is None:  # dropped by the writer: nothing for the live view
                    self._frame_idx += 1
                    continue
                try:
                    self._live.submit_frame(
                        frame,
                        self._frame_idx,
                        valid_bits=valid_bits,
                    )
                except Exception:
                    frame.close()
                    raise
                self._frame_idx += 1
        finally:
            await self._run(self.device.stop)

    async def _capture_into_writer(self, writer: ImageWriter[WriterSettings, Storage]) -> FrameLease | None:
        """Fill and commit one writer frame as one serialized, cancellation-safe device transaction. ``None`` when
        the writer dropped the frame."""

        def _grab() -> FrameLease | None:
            with writer.new_frame() as frame:
                self.device.grab_frame(out=frame)
            return writer.latest_frame()

        task = asyncio.create_task(self._run(_grab))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # run_in_executor work cannot be stopped once running. Wait for the transaction to settle so
            # its destination is not reused mid-write, then release a committed frame nobody will consume.
            with suppress(Exception):
                frame = await task
                if frame is not None:
                    frame.close()
            raise

    @property
    @stream("fast")
    def capture(self) -> CaptureStatus:
        """Where the latest :meth:`begin_batch` or :meth:`close_image` is, with its number and why it failed."""
        task, batch = self._task, self._batch
        if task is None:
            return CaptureStatus(batch=batch)
        if not task.done():
            state = CaptureState.COLLECTING if self._task_kind == "batch" else CaptureState.CLOSING
            return CaptureStatus(batch=batch, state=state)
        code, camera = AcquisitionIssueCode.ACQUISITION_VISIT_FAILED, self.device.id
        if task.cancelled():
            failure = Failure(code=code, msg=f"The capture of {camera} was cancelled.", loc=(camera,))
            return CaptureStatus(batch=batch, state=CaptureState.IDLE, failure=failure)
        if (exc := task.exception()) is not None:
            failure = Failure.from_error(exc, code=code, msg=f"The capture of {camera} failed.", loc=(camera,))
            return CaptureStatus(batch=batch, state=CaptureState.IDLE, failure=failure)
        state = CaptureState.DONE if self._task_kind == "batch" else CaptureState.CLOSED
        return CaptureStatus(batch=batch, state=state)

    @query()
    async def capture_state(self) -> CaptureState:
        """Lifecycle of the most recent :meth:`begin_batch`/:meth:`close_image` task. Non-mutating: the
        terminal state persists until the next task starts. Raises if the task failed."""
        task = self._task
        if task is None:
            return CaptureState.IDLE
        if not task.done():
            return CaptureState.COLLECTING if self._task_kind == "batch" else CaptureState.CLOSING
        if (exc := task.exception()) is not None:
            raise RuntimeError("The capture task failed.") from exc
        return CaptureState.DONE if self._task_kind == "batch" else CaptureState.CLOSED


class AreaCamera(Camera, kind=DeviceType.AREA_CAMERA, controller=AreaCameraController):
    """Driver interface for rectangular frames. ROI coordinates refer to the unbinned sensor, while frame
    destinations use the current ROI and binning."""

    trigger_mode: TriggerMode = TriggerMode.OFF
    trigger_polarity: TriggerPolarity = TriggerPolarity.RISING_EDGE

    _buffer_allocated = False

    @property
    @fact()
    @abstractmethod
    def sensor(self) -> CameraSensor:
        """The size of the sensor, and of 1 pixel on it."""

    @choice(options=list(PIXEL_FMT_TO_DTYPE.keys()))
    @stream()
    @abstractmethod
    def pixel_format(self) -> PixelFormat:
        """Sample format reported by the camera, including the number of valid bits."""

    @pixel_format.setter
    @abstractmethod
    def pixel_format(self, pixel_format: str) -> None: ...

    @property
    @stream()
    def pixel_type(self) -> Dtype:
        """Array storage dtype. Formats with 10, 12, or 14 valid bits use a 16-bit element."""
        return PIXEL_FMT_TO_DTYPE[cast("PixelFormat", str(self.pixel_format))]

    @integer(options=BINNING_OPTIONS)
    @stream()
    @abstractmethod
    def binning(self) -> int:
        """Sensor pixels per output pixel along each axis. A value of 2 combines a 2 by 2 region."""

    @binning.setter
    @abstractmethod
    def binning(self, binning: int) -> None: ...

    @number()
    @stream(label="Exposure Time", units="ms")
    @abstractmethod
    def exposure_time_ms(self) -> float:
        """Get the exposure time of the camera in ms."""

    @exposure_time_ms.setter
    @abstractmethod
    def exposure_time_ms(self, exposure_time_ms: float) -> None: ...

    @number()
    @stream(label="Frame Rate", units="Hz")
    @abstractmethod
    def frame_rate_hz(self) -> float:
        """Configured or estimated frame rate. Support for direct adjustment depends on the driver."""

    @frame_rate_hz.setter
    @abstractmethod
    def frame_rate_hz(self, value: float) -> None: ...

    # ==================== Sensor ROI ====================

    @abstractmethod
    def _get_roi(self) -> AreaROI:
        """Read the current ROI from hardware in sensor pixel coordinates."""

    @abstractmethod
    def _set_roi(self, roi: AreaROI) -> None:
        """Apply ROI to hardware. Values are pre-snapped by update_roi."""

    @property
    @stream(label="ROI Grid")
    @abstractmethod
    def roi_grid(self) -> ROIGrid:
        """Valid ROI sizes and alignment in sensor pixels at the current binning."""

    @property
    @stream(label="Sensor ROI")
    def roi(self) -> AreaROI:
        """Current sensor ROI in physical sensor pixels (pre-binning)."""
        return self._get_roi()

    @action(label="Update ROI")
    def update_roi(self, roi: AreaROI, *, snap: bool = True) -> AreaROI:
        """Apply a region in unbinned sensor pixels and read it back from the camera. With ``snap=False``,
        raise ``ValueError`` before changing the camera if the region falls outside the grid."""
        grid = self.roi_grid
        snapped = roi.snap(grid)
        if not snap and roi != snapped:
            raise ValueError(f"ROI {roi} does not conform to grid {grid}; nearest valid ROI is {snapped}")
        self._set_roi(snapped)
        return self._get_roi()

    @action(label="Reset ROI")
    def reset_roi(self) -> AreaROI:
        """Reset the sensor ROI to the full sensor."""
        return self.update_roi(AreaROI(x=0, y=0, w=self.sensor.size_px.x, h=self.sensor.size_px.y))

    @property
    @stream(label="Frame Size", units="px")
    def frame_size_px(self) -> IVec2D:
        """Output dimensions after cropping and binning."""
        roi = self.roi
        b = int(self.binning)
        return IVec2D(y=roi.h // b, x=roi.w // b)

    @property
    @stream(label="Frame Size", units="MB")
    def frame_size_mb(self) -> float:
        """Storage for one unpacked output frame, in decimal megabytes."""
        return (self.frame_size_px.x * self.frame_size_px.y * self.pixel_type.itemsize) / 1_000_000

    @property
    @stream(label="Frame Area", units="µm")
    def frame_area_um(self) -> Vec2D:
        """Physical extent of the ROI at the sensor, before optical magnification."""
        roi, pixel = self.roi, self.sensor.pixel_um
        return Vec2D(x=roi.w * pixel.x, y=roi.h * pixel.y)

    @property
    @stream("fast")
    @abstractmethod
    def stream_info(self) -> StreamInfo | None:
        """Acquisition telemetry when available. Buffer sizes count frames."""

    def effective_pixel_size_um(self, magnification: float = 1.0) -> Vec2D:
        """Size of a binned pixel at the specimen, given the optical magnification."""
        b = int(self.binning)
        pixel = self.sensor.pixel_um
        return Vec2D(x=pixel.x * b, y=pixel.y * b) / magnification

    @abstractmethod
    def _configure_trigger_mode(self, mode: TriggerMode) -> None:
        """Configure the trigger mode of the camera."""

    @abstractmethod
    def _configure_trigger_polarity(self, polarity: TriggerPolarity) -> None:
        """Configure the trigger polarity of the camera."""

    @abstractmethod
    def _start(self, frame_count: int | None = None) -> None:
        """Start capture with the configured trigger. A count of ``None`` requests continuous acquisition."""

    @abstractmethod
    def _allocate_buffer(self) -> None:
        """Allocate capture buffers. Driver primitive for allocate_buffer()."""

    def _free_buffer(self) -> None:
        """Release capture buffers. Override if the driver needs explicit cleanup."""

    def allocate_buffer(self) -> None:
        """Allocate capture buffers (releasing any existing first)."""
        self.free_buffer()
        self._allocate_buffer()
        self._buffer_allocated = True

    def free_buffer(self) -> None:
        """Release capture buffers."""
        self._free_buffer()
        self._buffer_allocated = False

    def start(
        self,
        frame_count: int | None = None,
        trigger_mode: TriggerMode = TriggerMode.ON,
        trigger_polarity: TriggerPolarity = TriggerPolarity.RISING_EDGE,
    ) -> None:
        """Reuse the capture buffers if allocated, apply the trigger settings, then start acquisition.
        A finite frame count is a request to the driver. The batch controller also counts frames and calls ``stop``."""
        if not self._buffer_allocated:
            self.allocate_buffer()
        self.trigger_mode = trigger_mode
        self.trigger_polarity = trigger_polarity
        self._configure_trigger_mode(self.trigger_mode)
        self._configure_trigger_polarity(self.trigger_polarity)
        self._start(frame_count)

    def grab_frame(self, *, out: np.ndarray) -> None:
        """Fill a writable, C-contiguous array in native byte order. Its shape must be (height, width) after
        binning and its dtype must match ``pixel_type``."""
        expected_shape = (self.frame_size_px.y, self.frame_size_px.x)
        expected_dtype = np.dtype(self.pixel_type.dtype)
        if out.shape != expected_shape:
            raise ValueError(f"Frame destination shape {out.shape} does not match {expected_shape}")
        if out.dtype != expected_dtype:
            raise TypeError(f"Frame destination dtype {out.dtype} does not match {expected_dtype}")
        if not out.flags.c_contiguous:
            raise ValueError("Frame destination must be C-contiguous")
        if not out.flags.writeable:
            raise ValueError("Frame destination must be writable")
        if not out.dtype.isnative:
            raise ValueError("Frame destination must use native byte order")
        self._grab_frame(out)

    def grab_frame_owned(self) -> np.ndarray:
        """Allocate, populate, and return one independently owned frame."""
        size = self.frame_size_px
        frame = np.empty((size.y, size.x), dtype=self.pixel_type.dtype)
        self.grab_frame(out=frame)
        return frame

    @abstractmethod
    def _grab_frame(self, out: np.ndarray) -> None:
        """Driver primitive that fills a validated destination completely or raises."""

    @abstractmethod
    def stop(self) -> None:
        """Stop the camera."""


__all__ = ["AreaCamera", "AreaCameraController", "AreaROI", "ROIGrid"]
