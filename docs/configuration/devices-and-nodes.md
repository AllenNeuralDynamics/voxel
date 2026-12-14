---
state: draft
---

# Devices and nodes

## Add a device

In `rig.yaml`, each entry under `devices` names a driver class in `target` and its constructor settings in `init`.
The entry runs in the station's process. [rigup](../packages/rigup/index.md) passes the entry's key to the driver as
`device_id`, and replaces a constructor argument that names another device with that device. A hub and the drivers
that depend on it must share a process.

For example, these entries share one ASI Tiger controller connection. `axis_label` is the letter on the controller,
independent of the name the rig gives the axis.

```yaml
devices:
  tiger_controller:
    target: vxl_drivers.tigerhub.TigerHub
    init: {box: COM3}

  x_axis:
    target: vxl_drivers.axes.asi.TigerLinearAxis
    init: {hub: tiger_controller, axis_label: X}
```

Constructing a hardware driver can open the physical device immediately. Check the configured ports, limits, and
laser safety controls before loading a physical rig. For work without hardware, the simulated devices live in
`vxl_core.devices`. [vxl-drivers](../packages/vxl-drivers/index.md) lists the hardware drivers and their targets.

## Run devices in another process

Devices under `nodes.<node_id>.devices` run in a process of their own. A node without an `address`, or with a local
one, is a subprocess that the station starts and stops. A node whose `address` names another computer is remote:

```yaml
nodes:
  camera_1:
    devices:
      cam_1:
        target: vxl_core.devices.camera.simulated.SimulatedCamera

  camera_2:
    address: tcp://10.0.0.12:5555
    devices:
      cam_2:
        target: vxl_core.devices.camera.simulated.SimulatedCamera
```

Set up each node computer with the node IDs and addresses from the rig, then start its nodes before the station opens
the instrument:

```bash
uv run vxl setup --nodes --node-address camera_2=tcp://10.0.0.12:5555
uv run vxl start
```

`vxl start` runs each node of `voxel.yaml` in its own process and starts it again when it stops.

The `vxl_spim/z-step-4-nodes` template runs each of its four cameras in its own node.
[Running a remote node](../packages/rigup/index.md#running-a-remote-node) covers the ports a node needs and what its
connection does and does not protect.

## Parts without a driver

Entries under `parts` describe components that have no driver, such as an objective or a filter. A part holds
facts, such as a filter's band, and runs in no process. Devices and the optics and wiring can refer to it by name;
[Parts](../packages/rigup/index.md#parts) shows the entry format.
