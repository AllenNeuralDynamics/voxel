# Banner TL50 Pro tower light with USB

`TL50IndicatorLight` drives a Banner Engineering TL50 Pro tower light on its USB cable (an IO-Link light behind an
FTDI converter) through Banner's `Tl50UsbLibraryx64.dll`.

| File | Role |
| --- | --- |
| `sdk.py` | ctypes binding of the library: enums from `Tl50UsbInterface.h`, value checks, return codes as `TL50Error`, the one-connection-per-process rule, connect retries |
| `light.py` | `TL50IndicatorLight`, the rigup device (kind `indicator_light`; there is no `vxl` contract for it): segment properties, actions, last-sent state |

## Setup

Banner's library is not redistributed. Copy `Tl50UsbLibraryx64.dll` (from Banner's TL50 Pro USB download, or the
classic voxel `indicator_light/banner_engineering/win64`) somewhere stable and point `dll_path` or `TL50_DLL` at it,
or put it on the DLL search path. Windows only; the FTDI driver must be installed (it is, if the cable shows up as a
COM port).

```yaml
devices:
  status_light:
    target: vxl_drivers.indicator_lights.tl50.TL50IndicatorLight
    init: {port: COM12, segments: 1, dll_path: C:/Spim/vendor/Tl50UsbLibraryx64.dll}
```

## Use

Properties act on `selected_segment` (0 = bottom), and each change re-sends that segment's whole state:
`animation`, `color`, `intensity`, `speed`, `flash_pattern`, `color2`, `intensity2`, `direction`. The light also
has `audible`. They are `@choice` streams whose options are the header's names in lower case ("lime green",
"two color flash", "three pulse"); a property takes only those exact names, while the actions also accept other
spellings ("LIME_GREEN", "lime-green"). `selected_segment` is an `@integer` stream, clamped to the configured
segments. `segment_states` and `custom_values` are read-only streams; `segments`, `port`, `library_version` and
`model` are facts.

The commands are `@action`s:

| Action | Does |
| --- | --- |
| `set_solid(color, segment=None, intensity="high")` | Steady color; all segments when `segment` is omitted |
| `set_flash(color, segment=None, speed, flash_pattern)` | Flashing color |
| `set_segment(segment, animation, color, ...)` | Any animation, every argument |
| `off(segment=None)`, `all_off()` | Segment(s) off; `all_off` also silences the audible |
| `set_custom_color(which, r, g, b)`, `set_custom_intensity(percent)`, `set_custom_speed_hz(hz)` | Values for "custom 1/2", "custom" intensity and speed; **kept by the light through power cycles** |

Opening switches every segment and the audible off, and so does `dispose()`, which the controller calls when it
shuts down. `all_off` is an action, not a failsafe: rigup runs failsafes on stop and on failure, and a status light
that went dark then would hide the failure it may be showing.

## Measured behaviour (DLL 1.0, TL50 on COM12)

- **Write-only.** No call reads anything back, so properties report what the driver last sent. `segment_states` shows
  it for every segment; `custom_values` is `None` for values not set this session.
- **No range checks.** The library and the light acknowledge every segment 0–9, whatever the tower has, as well as
  colour 99 and animation 9. The driver checks every value, and `segments` must be configured.
- **Timing.** Open takes about 0.4 s and each command about 0.19 s.
- **Closing.** After a close (`dispose()`), the port refuses to open for about 5 s ("could not be opened", −2). The first open that
  succeeds then takes about 4 s. The library imports `FT_CyclePort`, so it probably cycles the USB device. Opening
  retries for `connect_timeout_s` (default 10 s).
- **One connection per process.** The library keeps a single connection, so a second open is refused.
- **Before connecting,** calls return −7. A segment index above 9 returns −3.

## Tests

- `drivers/tests/test_tl50.py`: no hardware. It uses a fake of the library (`tl50_fake.py`) and includes a build
  from rig YAML.
- `drivers/tests/test_tl50_hardware.py`:
  `TL50_PORT=COM12 TL50_DLL=... pytest drivers/tests/test_tl50_hardware.py`. It shows every colour, animation,
  intensity, speed, pattern and direction for a person to watch, then leaves the light off.
  - It never writes the stored custom values.
  - It never sounds the buzzer; the audible is only ever set off.
  - `TL50_SEGMENTS` sets the tower's segment count.

Not verified: the number of segments on this tower (the light can't report it; the tests used 1), and the buzzer (deliberately never sounded).
