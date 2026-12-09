# Newport Agilis linear stage

Connect the AG-UC2 or AG-UC8 by USB and set `port` to its serial port. Each stage on the controller shares one
`AgilisHub`. On the AG-UC8, `channel` selects a pair of actuators and `axis` selects 1 or 2 within the pair.
Use channel 1 on the AG-UC2. Opening an axis applies the configured amplitude to both directions and
resets its step delay to zero.

```yaml
devices:
  agilis:
    target: vxl_drivers.axes.agilis.AgilisHub
    init:
      port: COM16
  stage_x:
    target: vxl_drivers.axes.agilis.AgilisLinearAxis
    init:
      hub: agilis
      model: AG-LS25
      channel: 1
      axis: 1
      step_amplitude: 16
```

**First setup.** With the stage free to travel its full range in both directions, call `calibrate`.
This can take several minutes. After `is_moving` clears, read `measured_step_size_um` and copy the two values
into `stage_x.init.step_size_um` in forward, backward order. Reopen the rig to use them. The example above
leaves these values unset so the axis can be calibrated before its first positioning move.
Recalibrate if the load or step amplitude changes.

**Each time the rig opens**, call `home`. The stage seeks the lower switch, backs off, and sets zero there.
On a `LinearAxisHandle`, use `await axis.call("home")`, then `await axis.wait_until_still()` and check
`await axis.fault.get()` before moving. Both `home` and `calibrate` return once started and can be stopped
with `await axis.halt()`. Positions are open-loop estimates in µm. While one AG-UC8 channel moves, the
other channels report their last position and cannot start a move.

An earlier revision ran on an AG-UC8 (firmware 2.2.1) with AG-M100N mirror mounts, including channel selection
and ±50-step moves. Homing, switch release, and calibration still need verification on an AG-LS25 or AG-LS25-27
linear stage. [Newport Agilis manual, §§2, 4.6 and 5.7](https://www.newport.com/medias/sys_master/npresources/h09/h14/9954519121950/Agilis%20Piezo%20Motor%20Driven%20Components%20User%20Manual/Agilis-Piezo-Motor-Driven-Components-User-Manual.pdf)
