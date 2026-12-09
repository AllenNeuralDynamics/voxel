# PI E-665 piezo axis

Install PI’s E-816 GCS DLL on the Windows computer connected to the controller, then install the
`pi-piezo` extra for `vxl-drivers`. Set the E-665 front-panel switches to **DIGITAL** and **SERVO OFF**
(down) so software controls the servo. The reported servo state reflects the last software command.
[PI E-665 manual, pp. 19–20](https://www.physikinstrumente.co.uk/en/?downloadFileUid=1917&downloadUid=138&type=5600#page=22)

This USB example uses a 100 µm stage with software limits of 5–95 µm. Use the travel of the attached
stage and its controller’s serial number. For RS-232, replace `serial_number` with a numeric `com_port`.

```yaml
devices:
  piezo_z:
    target: vxl_drivers.axes.pi.PIE665Axis
    init:
      serial_number: "111150532"
      travel_um: 100
      lower_limit: 5
      upper_limit: 95
```

Positions use the stage’s physical origin. The origin and travel limits stay fixed until the axis is
reopened. When software enables the servo, the driver reads the position, enables the loop, then
commands that measured position. The E-816 has no stop command, so `halt` retargets the axis to its
measured position. `go_home` starts a move to the configured home position. To wait for it on a
`LinearAxisHandle`, call `await axis.wait_until_still(timeout_s=2.0)` after `await axis.call("go_home")`.

The predecessor driver was tested on firmware `PI-E816 V3.25`. This port has only been tested without
hardware. Before acquisition, measure settling for the stage and load, including the smallest Z step
you plan to use, and set `settle_time_s` accordingly. The default is 30 ms. Check that the overflow
fault clears when the amplifier returns to range.
