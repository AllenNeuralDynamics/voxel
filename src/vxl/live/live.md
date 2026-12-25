# Live frames

The live path carries what each camera sees to the screens as compressed raw intensity data. Camera nodes produce
source frames; they do not render JPEGs, apply display levels, or know about profiles or channels. The control
computer routes the packed frames without decoding or recompressing their pixels, and clients own display
processing and composition.

"Live" names the frames; "preview" names the instrument's mode of exploring by hand. Frames also flow during a run.

## Ownership and routing

- The camera owns `camera_id`, source-stream identity, capture sequence, pixel geometry, valid bit depth, and
  encoding details.
- The instrument's `LiveRelay` reads the source header, checks the camera and stream ID, and attaches the
  stage position. `Station.live` forwards these frames from the open instrument.
- `StationService` publishes each frame under `frames.<camera>.<layer>`. The feed publisher
  attaches the current state cursor and forwards the camera's compressed packet.
- The client owns levels, color mapping, interpolation, layer composition, grouping pictures into panels, and other
  display state.

No histogram is carried on the source frame. A client that needs one can calculate it from the decoded pixels.

Each camera capture can produce two independently replaceable layers. Pixel coordinates below refer to the
captured array after the camera ROI and binning have been applied.

| Layer | Camera topic | Instrument output | Station | Feed topic | Source region |
| --- | --- | --- | --- | --- | --- |
| `overview` | `live` | `Instrument.live` | `Station.live` | `instrument.frames.<camera>.overview` | The read-out region, up to 2048 pixels wide |
| `viewport` | `live_viewport` | `Instrument.live` | `Station.live` | `instrument.frames.<camera>.viewport` | Current viewport plus overscan, up to 2048 pixels wide |

A camera topic is a rigup device topic. A feed topic is the dotted name that the readers of the feed get, under the
publisher's prefix (`stations.<id>.`).

The overview stays at a constant maximum width regardless of zoom. At the full viewport there is no separate
viewport layer to generate.

## Planes

`LiveView` (`Instrument.view.live`) tells a screen where each camera's picture lies:

- `planes`: the planes of the specimen that the active profile's cameras see. A `Plane` has `right` and `down`,
  its 2 screen directions as unit vectors in the specimen's axes, and a `Picture` for each camera in it. A
  `Picture` is the camera's read-out region in that plane: `corner`, `width` and `height`, in µm from the stage
  position. Cameras whose planes differ by less than 1° share a plane. A plane follows the stage: of the 2 stage
  axes that lie most in it, the first of x, y, z points right.
- `stream_revision`: it goes up whenever older frames are no longer valid.

The instrument keeps the planes as a `Computed` over what the devices last reported: the active profile, each
area camera's `sensor` and `roi`, and each router's `state`. Each router counts where it says it is, falling back to
the profile's position while it has not said or is between slots. So a hand-moved objective or a new region changes
the planes at once, without restarting the preview. A camera that no light path reaches, or that has not reported
its sensor and region yet, has no picture. Binning is not an input: it changes a pixel's size, not where the
picture lies.

The planes describe the picture being seen. The planner describes what a run images, from the saved positions,
region and binning. The 2 can differ when a device was moved by hand.

## Viewport

`Instrument.update_viewport(cameras, box)` zooms the cameras that a screen shows together. `box` is left, top,
width and height in µm in their shared plane, from the stage position; `None` shows each whole picture. The call is
refused when the cameras do not lie in 1 plane. For each camera, `Picture.viewport(box)` turns the box into fractions
of that camera's read-out frame, which go to the camera's `live_viewport`. The handle coalesces updates, so the
latest zoom wins with 1 call in flight. A camera outside the box keeps its previous viewport. The instrument keeps each camera's box and sends it again after new streams
or new planes, since the same box can then cover another part of the sensor. The call changes only what the live
image shows, so it waits for no command and restarts no activity.

For a viewport layer, the generator expands the requested viewport by `OVERSCAN_MARGIN`, currently 5% on each side,
and clamps it to the frame. `source_rect_px` records the actual integer sensor footprint represented by the pixels
after expansion and clamping. It is therefore not necessarily identical to the viewport the screen asked for.

The rectangle uses an inclusive floor for its origin and an exclusive ceiling for its end so partially covered
sensor pixels are not lost.

## Source-frame construction

`LiveFrame.from_source()` performs the complete sensor-frame transformation:

1. Resolve the normalized viewport to `source_rect_px` and crop the sensor array.
2. Keep native pixels if the crop fits the target width; otherwise resize to the exact target width while
   preserving aspect ratio, using OpenCV `INTER_NEAREST_EXACT`.
3. Normalize samples to canonical little-endian, right-aligned `uint16`.
4. Byte-shuffle the samples into a low-byte plane followed by a high-byte plane.
5. Compress the shuffled bytes with Zstandard level 1 and a frame checksum.
6. Construct the camera-owned header and payload.

The current limits are `OVERVIEW_WIDTH = 2048` and `RENDER_CAP = 2048`. `valid_bits` describes meaningful
sample bits independently of the 16-bit transport container.

## Wire format

Every source frame is independently decodable:

```text
9-byte prefix | MessagePack source header | Zstandard payload
```

The prefix contains the `VXSF` magic (Voxel source frame), framing version, and MessagePack header length. The
source header contains:

- source schema version and encoding identifier
- `camera_id`, `source_stream_id`, `frame_idx`, and `layer`
- optional `captured_at_unix_us`, when a true camera capture timestamp is available
- rendered `width` and `height`
- `sensor_width`, `sensor_height`, and `source_rect_px`
- `valid_bits` and uncompressed byte length

It intentionally excludes `channel_id`, histograms, levels, color maps, and display state.

A `FeedMessage[FeedFrame]` (`vxl_app.api.feed`) carries complete source packets to the readers of the feed, without parsing or
modifying them, as a `VXFP` packet (Voxel frame packet):

```text
9-byte prefix | MessagePack header | concatenated VXSF packets for topics with frames
```

The header carries a frame-feed cursor (`stream_id`, `seq`), `sent_at_unix_us`, a `full` flag, and a topic map.
Each populated topic carries its state-feed cursor, stage position, and source packet length. Its compressed
source packet follows the header in topic order. A null topic removes a layer and consumes no payload bytes.
A full message replaces the reader's entire set of frames, including when that set is empty. Each connection
starts with a full snapshot. Subsequent messages can combine updates when a reader falls behind.

The relay samples the last reported stage position when it sees a frame index higher than any retained index
for that camera. It keeps up to 16 such positions so both layers, including a later zoom of a stopped image,
use the same coordinates. An older index missing from the cache has unknown position. This is a relay-time
sample. Only the camera can supply an exposure timestamp.

A screen places each picture from its plane's `Picture` and the frame's `position_um`, so a stopped image keeps its
true place when the stage moves. A new `stream_revision` marks earlier images as stale. The station worker clears layers on frame-topic removals
and full snapshots.

State and frame cursors advance independently. Each frame carries the publisher's state cursor at publication.
A gap in frame-feed sequence numbers can result from updates merging while the reader is busy.

Every layer, including `overview`, is positioned from `source_rect_px`. The `layer` field selects replacement
and composition behavior; it never implies that the represented rectangle covers the full sensor.

## Scheduling and backpressure

`LiveGenerator.submit_frame()` is synchronous and non-blocking. It caches the latest raw frame, then
schedules layer generation on separate single-worker executors:

- The overview lane is skip-if-busy. If an overview is already being generated, the next overview is dropped
  instead of queued.
- The viewport lane is latest-wins. A new camera frame or viewport request cancels stale pending viewport work.
  Work already executing in its thread may finish, but its result is discarded.
- Overview and viewport generation do not block each other.

The controller also applies independent publication backpressure per layer. If the previous publication for a
layer is still in flight, that layer's new result is dropped without affecting the other layer. This produces the
best achievable live frame rate without allowing generation or transport queues to grow unbounded.

`set_viewport()` normally affects subsequent frames. While the camera is idle, it can instead regenerate a
viewport layer from the cached raw frame.

`LiveHealth` owns generation and publication counters and timing. `snapshot()` returns the current values and
resets them for the next reporting interval.

## Stream lifecycle

`source_stream_id` identifies a camera source stream used for preview or acquisition. Overview and viewport frames from
the same stream share it; `frame_idx` identifies the source capture within that stream.

`LiveGenerator.reset_stream()` cancels pending work, clears the cached raw frame, and creates a new
`source_stream_id`. The camera controller resets the stream when previewing starts and when an acquisition image
opens.

A relay reset ends the previous camera streams, clears their position caches, and accepts frames only from
the replacement stream IDs. The instrument increments `stream_revision` and reapplies the saved viewport
boxes. Applying a profile ends the current streams. A plane change resets the cameras currently streaming.
SPIM also resets the participating cameras when preview starts and during acquisition setup.

Stopping preview cancels pending generation. The generator retains the latest source for idle zoom until
it is cleared or the stream is reset. A retained acquisition frame holds a writer lease until the cache
and its rendering workers have released their references.

## Station client

The station page opens `/api/stations/<id>/feed/frames` in a worker. For each camera and layer the worker
keeps the newest pending packet. A full snapshot clears previous images. A newer sequence for the same
layer, including a removal, supersedes an in-progress decode. The worker decompresses the pixels and
occasionally computes a histogram from an overview. The renderer uses the two byte planes and the source
rectangle to place the image.

The page closes its frame socket while hidden and reconnects when visible. The Frames tab measures arrivals
on the client clock. A gap can therefore reflect page visibility or frame delivery as well as camera timing.
