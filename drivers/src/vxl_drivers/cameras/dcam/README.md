# Hamamatsu camera driver (DCAM-API)

`vxl_drivers.cameras.dcam.HamamatsuCamera` drives Hamamatsu cameras through **DCAM-API 4**. It was
developed and tested on an **ORCA-Flash4.0 V3 (C13440-20CU)** over USB3 (camera firmware 4.31.B,
DCAM-API module 26.11.4322, USB driver 1.2.6), with the headers of DCAM-SDK 4 v25.0.5.6964.

In `rig.yaml` (the entry's key is the camera's device id):

```yaml
devices:
  camera:
    target: vxl_drivers.cameras.dcam.HamamatsuCamera
    init:
      serial: "303083"                  # the number in DCAM's CAMERAID string "S/N: 303083"
      # pixel_size_um: {x: 6.5, y: 6.5} # default: read from the camera
      # dcamapi_dll: 'C:\Windows\System32\dcamapi.dll'   # or set DCAMAPI_DLL
```

and, to save an operator's edits in the active profile, in the instrument's `autosave`:

```yaml
autosave:
  camera: [exposure_time_ms, binning, pixel_format, sensor_mode, readout_speed]
```

Layout: `hamamatsu.py` is the Voxel driver, an `AreaCamera` written to follow `egrabber.py`. `sdk/`
holds everything else: `dcamapi.py` (ctypes declarations of the DCAM-API C interface), `dcam.py` (a thin
adapter: errors, typed property access by name, buffer/capture/wait calls), `ring.py` (capture ring and
drop accounting) and `features.py` (the property table installed as Voxel properties).

## What is (not) in the repository

* Nothing from Hamamatsu is committed. `sdk/dcamapi.py` declares the structures, constants and
  functions it uses from `dcamapi4.h` / `dcamprop.h` (the struct sizes and error codes are checked
  against the header in `tests/test_dcam_sdk.py`). The runtime, `dcamapi.dll`, comes with the
  **DCAM-API** driver installer (Windows: `C:\Windows\System32`; Linux: `/usr/local/lib/libdcamapi.so`);
  the SDK itself is not needed at run time. This replaces the vendored copies of Hamamatsu's sample
  wrapper (`dcam.py`, `dcamapi4.py`) the driver used before.
* DCAM is initialised once per process and never uninitialised (`dcamapi_uninit` closes every camera).
  The camera list is fixed at `dcamapi_init`; cameras are opened by serial number.
* Close HCImage and other DCAM applications first: a camera can be opened once.

## AreaCamera mapping (DCAM -> Voxel)

| Voxel                           | DCAM property / call                                              |
|---------------------------------|-------------------------------------------------------------------|
| `sensor.size_px`                | `IMAGE DETECTOR PIXEL NUM HORZ/VERT`                              |
| `sensor.pixel_um`               | `IMAGE DETECTOR PIXEL WIDTH/HEIGHT` (or the `pixel_size_um` init argument) |
| `exposure_time_ms`              | `EXPOSURE TIME` (s × 1000)                                        |
| `frame_rate_hz`                 | `INTERNAL FRAME RATE`. Read-only in AREA mode, where the exposure sets it; writable in PROGRESSIVE / DUAL LIGHT SHEET with the INTERNAL trigger source |
| `roi`, `roi_grid`, `update_roi` | `SUBARRAY HPOS/HSIZE/VPOS/VSIZE` (sensor pixels at any binning) and `SUBARRAY MODE` |
| `binning`                       | `BINNING` `1x1`/`2x2`/`4x4` -> 1/2/4 (1x1 only in light-sheet modes) |
| `pixel_format`                  | `IMAGE PIXEL TYPE` MONO8 / MONO12 / MONO16                         |
| `trigger_mode` OFF / ON         | `TRIGGER SOURCE` INTERNAL / `hardware_trigger_source` (EXTERNAL by default; SOFTWARE, MASTER PULSE) |
| `trigger_polarity`              | `TRIGGER POLARITY` POSITIVE / NEGATIVE                            |
| `stream_info.dropped_frames`    | exact: ring overflow + frames the camera's framestamp shows DCAM never received |
| `sensor_temperature_c`          | `SENSOR TEMPERATURE`                                              |

Extra driver members, declared for rigup: `hardware_trigger_source` (a `@choice` stream),
`software_trigger()` (an `@action`; `dcamcap_firetrigger`), `model` and `versions` (`@fact`s, read once), and
`sensor_temperature_c` (a slow stream). `stop()` is a `@failsafe`; `dispose()` stops the capture, frees the ring and
closes the camera, and is safe to call twice. `BUFFER_SIZE_MB` (DCAM ring, 2048) and `UNPACK_THREADS` (4) are class
constants, as in `egrabber.py`.

## Generated properties

Every other property the camera reports (94 with the three output-trigger array elements; the same
set in every sensor mode) is listed in `sdk/features.py` and exposed as a snake_case property, 78 in
all: sensor mode, readout speed and direction, defect / hot-pixel correction, DCAM trigger mode
(`dcam_trigger_mode`: NORMAL / START), trigger active / delay / times / global exposure, the readout
timing values, line interval and speed (light-sheet), image and buffer layout, the three output
triggers (`output_trigger_{1,2,3}_{source,polarity,kind,delay_ms,period_ms,...}`), master pulse,
conversion factor and offset, time/frame stamp producers. `tests/test_hamamatsu.py` checks that the table
plus the base mapping cover the camera's whole property list.

They are installed on `DcamFeatures`, a mixin of `HamamatsuCamera`, so rigup reads them with the rest of the
interface and runs them on the device thread. Each is a rigup stream: `sensor_mode` and `readout_speed` at the
normal tier, the others at the slow tier. Writable ones are `@choice` (options: the value texts DCAM offers now),
`@integer` or `@number` (DCAM's min, max and step, scaled), so a read carries its limits
(`cam.readout_direction.options`, `cam.trigger_delay_ms.maximum`) and a write is fitted to them; a value text that
is not an option raises `ValueError`.

Mode properties take their DCAM value text (`"EXTERNAL"`). Values DCAM gives in seconds are exposed in
ms (`*_ms`), the line interval in µs. Access is dynamic (READOUT DIRECTION is read-only in AREA mode; the
light-sheet timing values are writable only in PROGRESSIVE / DUAL LIGHT SHEET) and is checked when a value
is written: a non-writable property raises `ValueError`, as does reading a listed property another DCAM
model lacks. rigup reads every property when it builds a device, so on such a model the build reports the
property that cannot be read.

## ORCA-Flash4.0 V3 notes (measured on hardware)

* Full frame: 40.0 fps in MONO16, 53.0 in MONO12, 80.0 in MONO8 (`READOUT SPEED` 2; 30.0 fps at speed 1).
  MONO12 frames are the 16-bit value / 16 (checked against MONO16 frames on a dark field).
* `SUBARRAY` values apply only with `SUBARRAY MODE` ON and are checked against each other while it is on
  (`INVALIDSUBARRAY`), so the driver writes them with the mode OFF and turns it on last. Off-grid values
  are refused, not rounded (`INVALIDPARAM`); the grid is 4 px in AREA mode.
* Properties without DCAM's ACCESSREADY attribute (BINNING, SUBARRAY, IMAGE PIXEL TYPE, SENSOR MODE,
  READOUT SPEED, ...) cannot change while a buffer is allocated (`NOTSTABLE`). The driver then releases its
  ring and retries, and the next `start` allocates a ring for the new frame size. During capture they are
  refused; EXPOSURE TIME, trigger and output-trigger settings (ACCESSBUSY) can change while capturing.
* `dcamcap_stop` returns while the capture is still winding down; buffer calls in that window fail with
  BUSY. The adapter's `stop()` waits until DCAM leaves BUSY.
* The first frame arrives ~73 ms after `start`; on about one start in three it arrives ~525 ms after,
  with framestamp 14: the camera ran 14 frames before DCAM received one. Triggers sent in that
  window are lost the same way.
* SPLIT VIEW and DUAL LIGHT SHEET deliver two views per frame; `start` refuses them (`RuntimeError`)
  since a Voxel frame is one ROI.
* Property reads take ~4 µs (DCAM caches them), writes ~15 ms (a USB round trip). Nothing in the frame
  path writes properties.

## Acquisition design (and why)

DCAM allocates `BUFFER_SIZE_MB` as its capture ring (`dcambuf_alloc`; 244 full 16-bit frames, about 6 s
at 40 fps). Frame k of a capture lands in buffer frame `k % slots`, and DCAM overwrites old frames when
the ring is full; it has no queue to hand frames back. `dcambuf_alloc` is the path the DCAM docs call
most efficient: with user buffers (`dcambuf_attach`) `dcambuf_lockframe` is refused on this camera.

`grab_frame` copies the oldest unread frame straight into Voxel's buffer with `dcambuf_copyframe` (one
copy, 0.37 ms per full frame). MONO12 is unpacked with numba from `dcambuf_lockframe`'s pointer (1.0 ms
per full frame with 4 threads; numpy fallback 14 ms). `lockframe` itself copies each frame into a single
staging buffer (same pointer for every frame).

**Drop accounting is exact.** The ring tracks the oldest unread frame against DCAM's count of captured
frames (`dcamcap_transferinfo`): frames DCAM has overwritten, or whose slot the camera is about to refill,
count as `overflow` and are skipped; a frame whose slot was refilled during the copy is discarded and
counted the same way. Each frame also carries the camera's own frame counter (`framestamp`, produced by
the imaging device): a counter ahead of DCAM's frame index counts as `missed` (frames lost before DCAM).
The counter does not always start at 0 (see the start-up note above), so its offset (`stamp0`) is
taken from the first frame read and only gaps after that frame count. Start-up frames are not counted
as drops. Measured: 20 s free run at 40 fps loses nothing; a 2 s consumer
stall loses nothing; a 10 fps consumer on an 8-frame ring is fully accounted for (`r = grabbed +
overflow`, last framestamp = `stamp0 + r - 1`).

DCAM has no frame-count capture: with `start(frame_count=N)` the driver stops the capture once N frames
have been read or counted lost.

## Tests

* `tests/test_dcam_sdk.py`, `tests/test_dcam_ring.py`, `tests/test_hamamatsu.py`: no hardware. They run
  the binding, ring and driver against `tests/dcam_fake.py`, a fake `dcamapi.dll` that models this camera
  (property set, access rules, ring overwrite, framestamps, MONO12 packing).
* `tests/test_hamamatsu_hardware.py`: marker `hardware`, skipped unless `HAMAMATSU_SERIAL` is set:

  ```
  HAMAMATSU_SERIAL=303083 uv run pytest -m hardware drivers/tests/test_hamamatsu_hardware.py -v
  ```
