# vxl-drivers

**Connect Voxel's device interfaces to real microscope hardware.**

vxl-drivers contains the vendor-specific cameras, lasers, motion controllers, and related devices used by Voxel
instruments. The `vxl` package defines the device contracts, while [rigup](../rigup/) constructs the configured
devices and presents them through the same asynchronous handle API used for simulated hardware.

## Install

Install only the vendor extra that your hardware needs. From the Voxel workspace root, for example:

```bash
uv sync --package vxl-drivers --extra egrabber-camera
```

The extras are listed in [`pyproject.toml`](pyproject.toml). A Python extra may not install the vendor's native
runtime, device driver, firmware, or license.

## Documentation

- [Supported hardware and vendor extras](https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/packages/vxl-drivers/index.md)
- [Configure devices in a rig](https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/configuration/devices-and-nodes.md)
- [Write a driver](https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/development/write-a-driver.md)

Notes beside the code: the [ASI Tiger serial protocol](src/vxl_drivers/tigerhub/ops/README.md), the
[ASI Tiger axis checks on a real stage](src/vxl_drivers/axes/README.md), and the
[Hamamatsu DCAM camera driver](src/vxl_drivers/cameras/dcam/README.md) (ORCA-Flash4.0 V3).

vxl-drivers is part of the [Voxel](../) project and is available under its [MIT license](../LICENSE).
