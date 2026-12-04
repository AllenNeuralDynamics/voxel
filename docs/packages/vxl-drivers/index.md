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
| [Hamamatsu DCAM cameras]          | `vxl_drivers.cameras.dcam.HamamatsuCamera`           | Bundled DCAM-API 4 binding; DCAM runtime required    |
| PCO sCMOS cameras                 | `vxl_drivers.cameras.pco.PCOCamera`                  | `pco` package installed separately                   |
| Ximea cameras                     | `vxl_drivers.cameras.ximea.XimeaCamera`              | `ximea-camera` extra                                 |

[Hamamatsu DCAM cameras]: ../../../drivers/src/vxl_drivers/cameras/dcam/README.md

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
| TOPTICA iBeam smart laser        | `vxl_drivers.lasers.ibeam_smart.IBeamSmartLaser`      | Serial support included                                    |
| Vortran Stradus laser            | `vxl_drivers.lasers.stradus.StradusLaser`             | Serial support included                                    |
| Oxxius combiner                  | `vxl_drivers.lasers.oxxius.hub.OxxiusHub`             | Serial support included                                    |
| Oxxius LBX laser                 | `vxl_drivers.lasers.oxxius.lbx.OxxiusLBXLaser`        | Serial support included                                    |
| Oxxius LCX laser                 | `vxl_drivers.lasers.oxxius.lcx.OxxiusLCXLaser`        | Serial support included                                    |
| Oxxius LCX linked modulator      | `vxl_drivers.lasers.oxxius.lcx.OxxiusLCXModulator`    | The modulator of an LCX slot of an `OxxiusHub`             |
| MPDS controller                  | `vxl_drivers.modulators.mpds.hub.MPDSHub`             | Serial support included                                    |
| MPDS line, as a modulator        | `vxl_drivers.modulators.mpds.modulator.MPDSModulator` | One RF line of an `MPDSHub`                                |

The MPDS calibration command is `vxl-calibrate-mpds`; install the `mpds-calibration` extra for its plots.

The iBeam smart driver module, `drivers/src/vxl_drivers/lasers/ibeam_smart.py`, has its serial command set, a
configuration example and what is still unverified on hardware.

### Power meters

| Hardware                            | Target                                                 | Python support                                      |
| ----------------------------------- | ------------------------------------------------------ | --------------------------------------------------- |
| [Thorlabs PM100-series (SCPI/VISA)] | `vxl_drivers.power_meters.thorlabs.ThorlabsPowerMeter` | `thorlabs-power-meter` extra; VISA backend required |

[Thorlabs PM100-series (SCPI/VISA)]: ../../../drivers/src/vxl_drivers/power_meters/README.md

### Motion control

| Hardware                                 | Target                                     | Python support                                                         |
| ---------------------------------------- | ------------------------------------------ | ---------------------------------------------------------------------- |
| [ASI Tiger controller]                   | `vxl_drivers.tigerhub.TigerHub`            | Serial support included                                                |
| [ASI Tiger linear axis]                  | `vxl_drivers.axes.asi.TigerLinearAxis`     | Configured with a `TigerHub`                                           |
| Micronix MMC-100 controller              | `vxl_drivers.axes.mmc.MMCHub`              | Serial support included                                                |
| Micronix MMC-100 linear axis             | `vxl_drivers.axes.mmc.MMCLinearAxis`       | Moves to positions only (no steps or sweeps); `go_home` after power-on |
| [Newport Agilis AG-UC2 / AG-UC8][Agilis] | `vxl_drivers.axes.agilis.AgilisHub`        | Serial support included                                                |
| [Newport Agilis AG-LS25 stage][Agilis]   | `vxl_drivers.axes.agilis.AgilisLinearAxis` | Home each time the rig opens for open-loop positioning                 |
| [PI E-665 piezo (E-816)]                 | `vxl_drivers.axes.pi.PIE665Axis`           | `pi-piezo` extra and PI’s E-816 DLL for Windows                        |
| Thorlabs MFF101 flip mount               | `vxl_drivers.axes.thorlabs.MFF101`         | `thorlabs` extra                                                       |

[ASI Tiger controller]: ../../../drivers/src/vxl_drivers/tigerhub/ops/README.md
[ASI Tiger linear axis]: ../../../drivers/src/vxl_drivers/axes/README.md
[Agilis]: ../../../drivers/src/vxl_drivers/axes/agilis/README.md
[PI E-665 piezo (E-816)]: ../../../drivers/src/vxl_drivers/axes/pi/README.md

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
