# Thorlabs TSP01 Rev. B temperature and humidity logger

`TSP01BTemperatureSensor` reads a Thorlabs TSP01B USB logger through Thorlabs' `TLTSPB_64.dll`. The logger has an
internal temperature and humidity sensor and two sockets, TH1 and TH2, for external thermistor probes. Developed
and tested on a TSP01B (S/N M01221847, firmware 1.0.0, USB PID 0x80FA) with driver 1.0.262, from the Thorlabs TSP01
software 2.1.619.50.

| File | Role |
| --- | --- |
| `sdk.py` | ctypes binding of `TLTSPB.h`: discovery, `TLTSPB.open` (with the server workaround below), `Session` calls, status codes as `TSP01BError` / `SensorMissingError` |
| `sensor.py` | `TSP01BTemperatureSensor`, the rigup device of kind `temperature_sensor` |

## Setup

Install Thorlabs' TSP01 software. It puts `TLTSPB_64.dll` in `C:\Program Files\IVI Foundation\VISA\Win64\Bin` and
`thorFrameServer.exe` in `C:\ProgramData\Thorlabs\ThorFrame`, which is where the driver looks. `dll_path` /
`server_path`, or `TSP01B_DLL` / `TSP01B_SERVER`, override those paths. Windows only. The Rev. A logger (PID 0x80F8,
`TLTSP_64.dll`) is not supported.

In `rig.yaml`:

```yaml
devices:
  enclosure_temperature:
    target: vxl_drivers.temperature_sensors.tsp01b.TSP01BTemperatureSensor
    init: {serial_number: M01221847, channel: probe1}   # channel: internal (default), probe1 or probe2
```

`serial_number` may be omitted when one logger is attached. In `init`, `channel` also accepts the classic voxel names
`main`, `TH1` and `TH2`; a later write to `channel` takes only `internal`, `probe1` or `probe2`.

## Voxel contract

`TemperatureSensor` (`vxl.devices.temperature_sensor`) is the device kind `temperature_sensor`. Its one reading,
`temperature` in °C, streams; it is None when the selected sensor is missing. `SimulatedTemperatureSensor`
(`vxl.devices.temperature_sensor.simulated`) is the hardware-free stand-in. The driver releases the logger in
`dispose()`, which rigup calls when the device's controller closes.

Each property is a rigup stream or fact. Every property is read once when the device is built, then each stream is
polled at its tier: normal every 1 s, slow every 10 s by default.

| Property / operation | Declared as | TSP01B |
| --- | --- | --- |
| `temperature` | stream | The selected `channel`; None for an empty probe socket |
| `channel` | stream, choice | `internal`, `probe1` (TH1), `probe2` (TH2) |
| `relative_humidity_percent` | stream | Internal sensor |
| `internal_temperature_c`, `probe1_temperature_c`, `probe2_temperature_c` | slow stream | Each sensor; a probe reads None when its socket is empty |
| `temperature_offset_k`, `humidity_offset_percent` | slow stream | Offsets stored in the logger, -10 to 10 (selected channel for temperature) |
| `thermistor_parameters` | slow stream | Exponential model of each probe socket |
| `read_all()` | query | Every reading, plus the probes' thermistor resistance |
| `set_thermistor_parameters(probe, r0_ohm, t0_c, beta_k)` | action | Writes a probe socket's model to the logger |
| `model`, `serial_number`, `firmware_version`, `driver_version`, `manufacturer`, `production_date`, `resource` | fact | Identity |

The offsets are plain properties rather than rigup `@number` ones. A `@number` setter clamps an out-of-range value
to the limits before the driver sees it. Here that would write a wrong calibration into the logger, so out of range,
and NaN, raise `ValueError` instead.

## TSP01B behaviour (measured)

- **Communication server race.** The library does not open the USB HID device itself.
  - `TLTSPB_init` starts `thorFrameServer.exe` and connects to it over the named pipe
    `\\.\pipe\thorPipe<resource>`.
  - The server takes about 2.3 s to open the HID device before it listens, then waits 2 s for a client.
  - `TLTSPB_init` gives up on the pipe after about 2.3 s. On the test PC it lost every time, with 0xBFFC04FF "The
    driver has problems with the communication server". The driver log (`TL_TSP_LOG_PATH`) shows `Open OS pipe
    error`. The server log shows `Connect OS pipe timeout`.
  - The driver therefore starts the server itself, waits for its pipe and then calls `TLTSPB_init`, which connects at
    once. A cold open takes about 2.5 s.
- **Server lifetime.** The server exits about 3 s after its last session closes. An open in that window takes 0.1 s.
  Several sessions, from one or several processes, share it.
- **Timing.** Every reading is a new measurement of about 110 ms. The normal stream tier (`temperature` and the
  humidity) spends about 220 ms of each 1 s cycle measuring; the slow tier's three per-sensor temperatures spend about
  330 ms of each 10 s cycle.
- **Channels.** 11 internal, 12 TH1, 13 TH2. An empty socket returns 0xBFFC08FB (no such sensor). An unknown channel
  or a closed handle returns 0xBFFF0000.
- **Stored settings.** Each channel's temperature offset, the humidity offset and the probes' thermistor parameters
  are stored in the logger, which ships with factory values. This unit came with offsets of 0.235 K (internal) and
  0.813 %RH; the thermistor defaults are 10 kΩ, 25 °C, 3988 K. Thorlabs notes that the logger's EEPROM has a limited
  number of writes, so the driver writes only on an explicit set, never resets the device, and checks ranges first.
  The ranges are R0 50 to 250000 Ω, T0 -55 to 150 °C and beta 1000 to 10000 K.
- **Library quirks.** `getRsrcInfo` reports every logger as in use, open or not, so the driver ignores that flag.
  Resource names are `<vid>_<pid>_<serial>` in decimal (`4883_33018_M01221847`).

Not verified: a second logger on the same PC, and a thermistor in TH2 (only TH1 had a probe).

## Tests

- `drivers/tests/test_tsp01b.py`: no hardware. It runs the real binding against `drivers/tests/tsp01b_fake.py`, a fake
  library and server modelled on the measurements above, including the lost race. It includes a build from rig YAML
  and calls through a rigup handle. The fixtures `tsp_dll` and `tsp_lib` are in `drivers/tests/conftest.py`.
- `drivers/tests/test_tsp01b_hardware.py`: marker `hardware`, skipped unless `TSP01B_SERIAL` is set.
  - `TSP01B_PROBES` names the sockets with a thermistor (default `probe1`).
  - The tests are read-only unless `TSP01B_ALLOW_WRITE=1`. That writes an offset and the thermistor parameters of an
    empty socket, then restores them.

  ```
  TSP01B_SERIAL=M01221847 pytest -m hardware drivers/tests/test_tsp01b_hardware.py -v
  ```
