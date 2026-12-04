---
state: draft
---

# vxl-drivers

vxl-drivers connects Voxel's device interfaces to real microscope hardware: the vendor-specific cameras, lasers,
motion controllers, and related devices that Voxel instruments use. The `vxl` package defines the device contracts,
and [rigup](../rigup/index.md) constructs the configured devices and presents them through the same asynchronous
handle API as simulated hardware. [Devices and nodes](../../configuration/devices-and-nodes.md) shows how a rig file
names these drivers.

## Supported hardware

These integrations are in the package. Actual operation also depends on compatible hardware, firmware,
operating-system drivers, and vendor runtimes.

### Cameras

| Hardware                          | Target                                               | Python support                                       |
| --------------------------------- | ---------------------------------------------------- | ---------------------------------------------------- |
| Vieworks through Euresys eGrabber | `vxl_drivers.cameras.egrabber.VieworksCamera`        | `egrabber-camera` extra                              |
| Hamamatsu DCAM cameras            | `vxl_drivers.cameras.dcam.hamamatsu.HamamatsuCamera` | Bundled Python wrapper; native DCAM runtime required |
| PCO sCMOS cameras                 | `vxl_drivers.cameras.pco.PCOCamera`                  | `pco` package installed separately                   |
| Ximea cameras                     | `vxl_drivers.cameras.ximea.XimeaCamera`              | `ximea-camera` extra                                 |

### Lasers and AOTFs

A laser implements `vxl.devices.light.laser.Laser`. A line of an AOTF, or an AOM, implements
`vxl.devices.light.modulator.Modulator`. A box that several of them share is a hub, and each of them takes it as
`hub` in its `init`.

| Hardware                         | Target                                                | Python support                                             |
| -------------------------------- | ----------------------------------------------------- | ---------------------------------------------------------- |
| Coherent Genesis MX laser        | `vxl_drivers.lasers.genesis_mx.GenesisMXLaser`        | `coherent-laser` extra                                     |
| MPB VFL laser                    | `vxl_drivers.lasers.mpb_vfl.MpbVflLaser`              | Serial support included                                    |
| Coherent OBIS LX/LS laser        | `vxl_drivers.lasers.obis.laser.ObisLaser`             | Serial support included; direct port or 1 channel of a hub |
| Coherent OBIS LaserBox or Remote | `vxl_drivers.lasers.obis.hub.ObisHub`                 | Serial support included                                    |
| Cobolt Skyra line laser          | `vxl_drivers.lasers.skyra.laser.SkyraLaser`           | Serial support included; one line of a hub                 |
| Cobolt Skyra                     | `vxl_drivers.lasers.skyra.hub.SkyraHub`               | Serial support included                                    |
| Vortran Stradus laser            | `vxl_drivers.lasers.stradus.StradusLaser`             | Serial support included                                    |
| Oxxius combiner                  | `vxl_drivers.lasers.oxxius.hub.OxxiusHub`             | Serial support included                                    |
| Oxxius LBX laser                 | `vxl_drivers.lasers.oxxius.lbx.OxxiusLBXLaser`        | Serial support included                                    |
| Oxxius LCX laser                 | `vxl_drivers.lasers.oxxius.lcx.OxxiusLCXLaser`        | Serial support included                                    |
| Oxxius LCX linked modulator      | `vxl_drivers.lasers.oxxius.lcx.OxxiusLCXModulator`    | The modulator of an LCX slot of an `OxxiusHub`             |
| MPDS controller                  | `vxl_drivers.modulators.mpds.hub.MPDSHub`             | Serial support included                                    |
| MPDS line, as a modulator        | `vxl_drivers.modulators.mpds.modulator.MPDSModulator` | One RF line of an `MPDSHub`                                |

The MPDS calibration command is `vxl-calibrate-mpds`; install the `mpds-calibration` extra for its plots.

### Power meters

| Hardware                          | Target                                                 | Python support                                      |
| --------------------------------- | ------------------------------------------------------ | --------------------------------------------------- |
| Thorlabs PM100-series (SCPI/VISA) | `vxl_drivers.power_meters.thorlabs.ThorlabsPowerMeter` | `thorlabs-power-meter` extra; VISA backend required |

The driver module, `drivers/src/vxl_drivers/power_meters/thorlabs.py`, has setup notes and a configuration example.

### Temperature sensors

A temperature sensor implements `vxl.devices.temperature_sensor.TemperatureSensor`.

| Hardware                                              | Target                                                           | Python support                                          |
| ----------------------------------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------- |
| Thorlabs TSP01 Rev. B temperature and humidity logger | `vxl_drivers.temperature_sensors.tsp01b.TSP01BTemperatureSensor` | Thorlabs TSP01 software (`TLTSPB_64.dll`); Windows only |

The driver README, `drivers/src/vxl_drivers/temperature_sensors/tsp01b/README.md`, has setup notes and the measured
behaviour of the logger.

### Motion control

| Hardware                     | Target                                 | Python support                                                         |
| ---------------------------- | -------------------------------------- | ---------------------------------------------------------------------- |
| ASI Tiger controller         | `vxl_drivers.tigerhub.TigerHub`        | Serial support included                                                |
| ASI Tiger linear axis        | `vxl_drivers.axes.asi.TigerLinearAxis` | Configured with a `TigerHub`                                           |
| Micronix MMC-100 controller  | `vxl_drivers.axes.mmc.MMCHub`          | Serial support included                                                |
| Micronix MMC-100 linear axis | `vxl_drivers.axes.mmc.MMCLinearAxis`   | Moves to positions only (no steps or sweeps); `go_home` after power-on |
| Thorlabs MFF101 flip mount   | `vxl_drivers.axes.thorlabs.MFF101`     | `thorlabs` extra                                                       |

In Python, `TigerXYZStage` groups three constructed axes. Its `raster_scan()` returns a `TigerRasterScan` with X as
the fast axis and Y as the slow axis; X and Y must share a controller card. To watch a Tiger stage's position live,
run `uv run python -m vxl_drivers.axes.tiger_stage --port COM3`.

## Vendor extras

Install only the optional dependency that the configured hardware needs. From the Voxel workspace, for example:

```bash
uv sync --package vxl-drivers --extra egrabber-camera
```

The available extras are listed in `drivers/pyproject.toml`. A Python extra may provide bindings without installing
the vendor's native runtime, device driver, firmware, or license, so follow the vendor's installation requirements as
well.

## Add a driver

[Write a driver](../../development/write-a-driver.md) covers the device interfaces, rigup declarations, and checks
that a new driver needs.
