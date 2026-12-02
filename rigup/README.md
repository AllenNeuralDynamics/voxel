# rigup

**Control Python hardware through one asynchronous API, whether devices run locally, in a managed subprocess, or on
another machine.**

rigup is a hardware-control library for applications that need process isolation or distributed device hosting
without maintaining separate client APIs. Drivers expose operations and properties, a `Rig` constructs the requested
topology, and callers interact with every device through a `DeviceHandle`.

> [!WARNING]
> rigup is under active development. Its public API and wire protocol may change before the first stable release.

## Install

From the Voxel workspace root:

```bash
uv sync --package rigup
```

[`examples/simulated_rig.py`](examples/simulated_rig.py) runs every feature on simulated devices.

## Documentation

The guide covers defining devices, configuring and opening a rig, placing devices on nodes, coordinating activities,
and running a remote node:
[rigup in the Voxel docs](https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/packages/rigup/index.md).

rigup is part of the [Voxel](../) project and is available under its [MIT license](../LICENSE).
