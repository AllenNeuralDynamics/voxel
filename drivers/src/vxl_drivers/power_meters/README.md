# Thorlabs PM100-series power meters

Install the `thorlabs-power-meter` extra for `vxl-drivers` and a VISA backend on the computer connected to the meter.
The meter must appear in VISA through its USBTMC interface. A TLPM-only USB driver does not expose that interface.
Connect a compatible sensor before opening the meter and keep it attached during use.

In `rig.yaml`, use the resource address reported by VISA and set `wavelength` to the light source's wavelength in nm.

```yaml
devices:
  meter:
    target: vxl_drivers.power_meters.thorlabs.ThorlabsPowerMeter
    init:
      resource: "USB0::0x1313::0x8078::YOUR_SERIAL::INSTR"
    defaults:
      wavelength: 561
      averaging_count: 10
      autorange: true
```

Opening the meter selects absolute power, disables delta mode, and preserves the other sensor corrections.
Use Voxel for configuration while the meter is open. Readings are in mW. Allow the light to settle before reading.

If averaging takes longer than the default two seconds, increase `timeout_s` under `init`.
Set `visa_library` there to select a particular VISA backend.

Hardware verification with a PM100-series meter and sensor is pending.
