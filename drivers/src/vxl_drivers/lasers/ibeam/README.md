# TOPTICA iBeam smart

Close TOPAS so Voxel can open the laser’s USB virtual COM port or RS-232 port. Serial support is included with
`vxl-drivers`. This example connects a two-channel head on `COM14`.

```yaml
devices:
  laser_405:
    target: vxl_drivers.lasers.ibeam.IBeamSmartLaser
    init:
      port: COM14
      max_power_mw: 5
```

Opening the driver switches the diode off. Channel 2 is the main power channel and channel 1 supplies bias.
`max_power_mw` caps each channel’s setpoint. The `measured_power_mw` reading is an estimate from diode current.
Use an optical power meter to check the combined output or measure how long it takes to settle after switch-on.

If the head has TOPTICA’s pulse option, set `digital_modulation: true` to expose its TTL input. Disable channel 1
before selecting digital mode. The input gates only channel 2, so an enabled bias channel could keep emitting
with TTL low. [TOPTICA pulse option](https://www.toptica.com/fileadmin/Editors_English/11_brochures_datasheets/01_brochures/toptica_iBeam_smart_sp.pdf#page=13). [Channel behavior](https://micro-manager.org/Toptica_iBeamSmartCW)

An earlier revision was checked on an iBEAM-SMART-CD-405HP4X running firmware iBPs-001A01-05. Those checks
covered read-only serial queries. Emission commands and optical response to a TTL signal still need a hardware check.
