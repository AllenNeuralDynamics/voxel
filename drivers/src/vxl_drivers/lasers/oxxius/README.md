# Oxxius L4cc / L6cc combiner

Serial support is included with `vxl-drivers`. Close Oxxius Software so Voxel can open the combiner's COM port.
The hub opens the port and finds the lasers in its slots; each laser names its slot. This example is an L6cc on
`COM4` with an LBX in slot 6 and an LCX, with the combiner's modulator, in slot 3.

```yaml
devices:
  oxxius_hub:
    target: vxl_drivers.lasers.oxxius.hub.OxxiusHub
    init: {port: COM4, model: L6cc}
  laser_405:
    target: vxl_drivers.lasers.oxxius.lbx.OxxiusLBXLaser
    init:
      hub: oxxius_hub
      prefix: L6
      wavelength: 405
      current_calibration: {kind: polynomial, coefficients: [-10.534, 0.915, 0.0081], domain: [10.6, 100]}
  laser_561:
    target: vxl_drivers.lasers.oxxius.lcx.OxxiusLCXLaser
    init: {hub: oxxius_hub, prefix: L3, wavelength: 561, max_power_mw: 220}
  modulator_561:
    target: vxl_drivers.lasers.oxxius.lcx.OxxiusLCXModulator
    init: {hub: oxxius_hub, prefix: L3, max_output_power_mw: 200}
```

The hub's `installed_lasers` lists each populated slot: an LBX by its model, such as `LBX-405-180`, and an LCX
by its serial number. A laser must name a slot that holds its kind of laser.

Opening an LBX turns its emission off and puts it in software control. In software and analog control it holds a
power. In digital control it holds a current, in percent of its nominal current (up to 125 %), and
`current_calibration` turns a power into that current. Its domain is in percent, with endpoints in steps of 0.1 %.
The laser changes control mode only while off, so a change while it is on turns it off and on again.

Opening an LCX stops it, and it is slow to start again: set `startup_delay_s` to its warm-up. Its power is set from
software only; its TTL and analog wires go to the combiner's modulator of its slot. The modulator links its power
(`PL<n>`, in mW at full scale) and switches the combiner's inputs for the slot (`TTL<n>`, `AM<n>`). Off, it switches
both inputs off and links 0 mW.

Every setting is read back: an LCX answers a power command with `timeout10` even when it applies it. A reply that
does not arrive leaves the port out of step, and the hub refuses every later command until it is opened again.

Checked on an L6cc (firmware 1.0.54) over its COM port, with LBX-405-180, LBX-488-200 and LBX-638-180 lasers
(3.2.30) and a 561 nm LCX (7.310). All slots: discovery and readings. The LBX-405-180: control modes, setpoints,
rigup controllers, and emission in software control (its own reading settled at 4.2 mW for 5 mW within a second).
The LCX: power and on/off. Its modulator: linked power and inputs in digital and analog control. Still to check with
a signal on the wires and a power meter: digital and analog emission, and optical power.

The [hardware tests](../../../../tests/lasers/oxxius/test_hardware.py) say which environment variables run them.
