---
state: draft
---

# Instrument configuration

`rig.yaml` describes an installed microscope. A driver tells Voxel how to talk to a device. The rig explains how
the devices work together, from the axes that move the specimen to the wires that start a camera.

See the [`rig.yaml` field reference](../reference/config-files/rig.md) for accepted values and a complete example.

## Name and ID

An instrument's name is the name of its folder: `demo.voxel` is the instrument `demo`. Its ID is the `id` line of
`rig.yaml`. Voxel writes that line when it creates the instrument, or the first time a hand-written instrument opens.
Keep the ID when you rename the folder: the station's records find the instrument by its ID.

`model` is the lab's own label for the kind of microscope, such as `exaSPIM`. The top-level `target` selects the
instrument kind, such as `vxl_instruments.spim.Microscope`.

## Devices and parts

Each entry under `devices` names a driver and its constructor settings. Devices listed there run with the station.
Put devices under `nodes` to run them in a subprocess or on another computer. The station uses
[rigup](../packages/rigup/index.md) to open them through the same handle interface either way.
[Devices and nodes](devices-and-nodes.md) shows both.

Use `parts` for components the rig needs to describe even when they have no driver, such as an objective or a
filter. The optics and wiring can refer to both parts and devices.

## Stage, optics, and wiring

The `stage` assigns a device to each specimen axis, `x`, `y`, and `z`. An axis may also give a `specimen` range in
micrometers, which keeps imaging inside part of the device's travel. The `optics` graph follows light from sources to
the specimen and from the specimen to detectors. A selector such as a filter wheel changes the path according to its
position.

The `wiring` names the sending pin and receivers of each physical signal. A SPIM instrument adds a `scan`, which says
which axis one capture moves, whether it steps or sweeps, and which device sets the rhythm. In
[the simulated instrument](../overview/first-run.md), the scan steps Z, paced by the signal generator, and the wiring
tells Voxel which of the generator's signals trigger the camera and advance the Z axis.

## Saved device settings

For devices on the active profile's light paths, `autosave` lists the properties whose operator edits Voxel saves into
that profile; `*` saves every writable property. The profile's values belong to
[instrument state](../overview/concepts.md#profiles-and-tasks), not to `rig.yaml`.
