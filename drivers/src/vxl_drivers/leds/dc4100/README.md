# Thorlabs DC4100 / DC4104 LED driver

Four LED channels on one unit, laid out like the Tiger controller: `box.py` is the serial protocol (the `TigerBox`
of this package, no rigup), `hub.py` is `DC4100Hub`, the rigup device that owns the unit and reserves its channels
(the `TigerHub`), and `led.py` is `DC4100LED`, one device per channel (the `TigerLinearAxis`). Developed and tested
on a DC4104 (S/N M00959046, firmware 1.4.0) on COM13.

```yaml
devices:
  led_driver:
    target: vxl_drivers.leds.dc4100.DC4100Hub
    init: {box: M00959046}          # or COM13, or the USB serial TL8CB9I1
    # init: {box: COM13, selection_mode: multi}   # optional: "multi" / "single"; default leaves the unit's setting
  led_470:
    target: vxl_drivers.leds.dc4100.DC4100LED
    init: {hub: led_driver, channel: 1, wavelength: 470}
  led_530:
    target: vxl_drivers.leds.dc4100.DC4100LED
    init: {hub: led_driver, channel: 3, wavelength: 530}
```

The hub is a `generic` device and each channel a `laser`; rigup passes the entry's key as `device_id` and the built
hub as `hub`, so the hub and its LEDs must share a process. A wire that drives a channel's modulation input names it
`led_470/analog_in`.

No Thorlabs software is needed: the unit is an FTDI virtual COM port (VID 0x1313, PID 0x8066) speaking ASCII at
115200 baud, and the command set (from the format strings of Thorlabs' `TLDC4100_64.dll`) is in `box.py`'s
docstring. Channels are numbered 1-4 as on the front panel; the wire protocol's 0-based index stays inside `box.py`.

## Voxel contract

`DC4100LED` implements `vxl.devices.light.Laser`, so the instrument can use each channel as a light source. Its
`unit` is **mA**: its power is the LED's drive current, not an optical power, which an LED driver cannot measure.
mA is what the unit sets (whole mA, and the setpoint keeps its meaning when the limit changes); a percentage would
look like a share of the rated optical power, which an LED's light is not linear in. A profile gives each LED's
power in mA, such as `25 mA`. The `off` failsafe switches the channel off; `stop` in `vxl devices shell` runs it.

| Voxel                       | DC4100                                                                                |
|-----------------------------|---------------------------------------------------------------------------------------|
| `on` / `off`                | `O ch 1` / `O ch 0`, read back (an LED needs no warm-up)                              |
| `is_on`                     | `O? ch` (cached by the hub)                                                           |
| `power`, `set_power`        | `CC ch mA`: whole mA (rounded, read back)                                             |
| `power_range`               | 0 mA to the user limit `current_limit_ma` (`L`); `set_power` refuses a value outside   |
| `control_mode` software     | operation mode 0, constant current                                                    |
| `control_mode` analog       | operation mode 2, external control: the channel's modulation input sets the current   |
| `pins`                      | `analog_in` (analog, in): the channel's modulation input; no digital pin              |
| `wavelength`                | `WL? ch`, else the `wavelength` init argument (required: these heads store none)      |

The operation mode is shared by all four channels, so `set_control_mode` is refused while another channel is on;
if this channel is on, it is switched off for the change and on again, in one transaction. `digital` and `mixed`
control are refused: the unit has no digital gate input.

Extra channel properties: `current_percent` (setpoint in % of the user limit), `current_limit_ma` (`L`),
`max_current_limit_ma` (`ML`), `brightness_percent` (`BP`, read-only), `led_connected` and `faults` (streams), and the
facts `channel`, `forward_bias_v`, `head_name`, `head_serial_number`, `head_type`, read once when the device opens.
Hub facts: `model`, `serial_number`, `firmware_version`, `manufacturer`, `port`. Hub streams: `operation_mode`,
`selection_mode`, `display_brightness_percent`, `status_register`, `faults`, `reserved_channels`. The hub's `all_off`
failsafe switches every channel off.

## DC4104 behaviour (measured)

* Set commands reply nothing, even when refused; the old value stays and only `E?` tells. Every write is therefore
  followed by `E?` (about 14 ms per exchange) and a refusal raises `DC4100Error` with the unit's code: 3 out of range,
  9 wrong mode, 11 unknown command (answered at once, ahead of `E?`), 13 invalid parameter (e.g. `CC 1 2.5`),
  25 invalid channel, 37 clipped to limit.
* A setpoint above the user limit, or a limit above the maximum limit, is clipped to it (error 37). Values above
  1000 mA are refused. Lowering a limit lowers what it caps.
* **Selection mode.** In single mode (this unit's setting) switching a channel on switches the others off. Writing
  `SM` switches every output off, even when the value does not change.
* The operation mode is shared by all channels, so the hub changes it only while every other output is off. Outputs still
  gate the channels in external mode. `BP` is writable only in brightness mode; the hub moves a unit left in
  brightness mode to constant current on open.
* The heads on this unit have no memory (type 255): name and serial number read `n/a`, wavelength and forward bias 0.
* Status register bit 28 (interface refresh) is set after output changes; it is not a fault.

Not verified: the current produced by an external modulation signal (no signal source was connected), and what
the "LED limit" status bits indicate.

## Polling

rigup polls each device's streams at its tier's rate. Four channels reading the unit themselves would keep the serial
line about half busy, so the hub caches them, as `TigerHub` does: a fast poller (`poll_interval_s`, 0.5 s) reads
the status register and each reserved channel's output; a slow one (5 s) reads the mode, setpoints and limits.
Writes through the hub update the cache at once, so it only lags front-panel changes. Checks before a mode change
read the unit directly.

## Tests

* `tests/test_dc4100_box.py`, `tests/test_dc4100.py`: no hardware. They run the real `SerialTransport` and drivers
  against `tests/dc4100_fake.py`, a fake unit behind a fake pyserial port modelled on the measurements above.
* `tests/test_dc4100_hardware.py`: marker `hardware`, skipped unless `DC4100_PORT` is set. It saves every setting
  before the run and restores it after, and switches channels 2 and 3 (`DC4100_CHANNELS`) on at 10-20 mA:

  ```
  DC4100_PORT=COM13 pytest -m hardware drivers/tests/test_dc4100_hardware.py -v
  ```
