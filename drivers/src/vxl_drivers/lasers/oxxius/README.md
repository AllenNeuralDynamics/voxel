# Oxxius L4cc / L6cc combiner

Serial support is included with `vxl-drivers`. Close Oxxius Software so Voxel can open the combiner's COM port.
The hub opens the port and finds the lasers in its slots; each laser names its slot. This example is an L6cc on
`COM4` with an LBX in slot 5 and an LCX, with the combiner's modulator, in slot 3.

```yaml
devices:
  oxxius_hub:
    target: vxl_drivers.lasers.oxxius.hub.OxxiusHub
    init: {port: COM4, model: L6cc}
  laser_488:
    target: vxl_drivers.lasers.oxxius.lbx.OxxiusLBXLaser
    init:
      hub: oxxius_hub
      prefix: L5
      wavelength: 488
      current_calibration:  # from vxl-calibrate-lbx, shortened
        kind: piecewise_linear
        domain: [15, 100]
        points: [[15, 3.3], [21, 14.1], [39, 50.9], [65, 113.1], [100, 197.3]]
  laser_561:
    target: vxl_drivers.lasers.oxxius.lcx.OxxiusLCXLaser
    init: {hub: oxxius_hub, prefix: L3, wavelength: 561, max_power_mw: 220}
  modulator_561:
    target: vxl_drivers.lasers.oxxius.lcx.OxxiusLCXModulator
    init: {hub: oxxius_hub, prefix: L3, max_output_power_mw: 200}
```

The hub's `installed_lasers` lists each populated slot: an LBX by its model, such as `LBX-405-180`, and an LCX
by its serial number. A laser must name a slot that holds its kind of laser.

Opening an LBX turns its emission off and puts it in software control. Its power is in mW at the laser head, as the
laser reads it. In software and analog control the laser holds that reading. In digital control it holds a current, in
percent of its nominal current (up to 125 %), and `current_calibration` turns a power into that current. Its domain is
in percent, with endpoints in steps of 0.1 %. The laser changes control mode only while off, so a change while it is
on turns it off and on again. On an LBX-488-200 at its fiber output, the two modes gave the same light within 0.2 %
from 50 to 190 mW. Below 20 mW the laser's power control misses its setpoint: it held 4.2 mW for 5 mW.

`vxl-calibrate-lbx rig.yaml` measures the laser's own reading against its current for each LBX in the rig file, one
after another, or for those named after the file. It needs no power meter. It asks whether the beam path is safe. Then
each laser emits in current control while its current steps from 0 to 100 % (`--to` stops sooner), about 3.5 minutes
each. It saves `<id>.yaml` in `calibrations/` next to the rig file, to paste into the laser's init.

An LBX's light settles after it turns on or its current drops a long way. On an LBX-488-200 at the fiber, against its
calibration sweep: turned on at 96 % current, it read 6 % high at 0.5 s, 1 % at 10 s and 0.1 % at 30 s; dropped from
100 % to 20 %, it read 8 % low at 0.5 s, 1.2 % at 10 s and 0.3 % at 30 s. Set `startup_delay_s` if the first frames
after `on()` need it.

Opening an LCX stops it, and it is slow to start again: set `startup_delay_s` to its warm-up. Its power is set from
software only; its TTL and analog wires go to the combiner's modulator of its slot. The modulator links its power
(`PL<n>`, in mW at full scale) and switches the combiner's inputs for the slot (`TTL<n>`, `AM<n>`). Off, it switches
both inputs off and links 0 mW.

Every setting is read back: an LCX answers a power command with `timeout10` even when it applies it. An LBX whose
emission has been off for a second is busy after `L 1` for about 0.6 ms per mW of its power setpoint. A command sent
then can get a reply cut short (`.00` for `0.00`), or `timeout10`, with the laser's late reply taking the next
command's place. So the hub reads the setpoint before `L 1`, and sends nothing until the laser is ready. A reply that
does not arrive leaves the port out of step, and the hub refuses every later command until it is opened again.

Checked on an L6cc (firmware 1.0.54) over its COM port, with LBX-405-180, LBX-488-200 and LBX-638-180 lasers
(3.2.30) and a 561 nm LCX (7.310). All slots: discovery and readings. The LBX-405-180: control modes, setpoints,
rigup controllers, and emission in software control (its own reading settled at 4.2 mW for 5 mW within a second).
The LBX-488-200, with a Thorlabs PM100D at the fiber output: its busy time after `L 1` from 5 to 200 mW, 80 clean
starts, its reading against current, and its light in power and current control. Two sweeps read the same to 0.1 mW
at every current, and power held for 60 s stayed within 0.75 % of the calibration sweep. The LCX: power and on/off.
Its modulator: linked power and inputs in digital and analog control. Still to check with a signal on the wires: digital
and analog emission. Still to check with a power meter: the other lasers.

The [hardware tests](../../../../tests/lasers/oxxius/test_hardware.py) say which environment variables run them.
