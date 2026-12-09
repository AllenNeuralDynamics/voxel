---
state: draft
---

# Write a driver

## Pick the device class

A driver implements the `vxl` device interface for its kind of device, such as `vxl.devices.light.laser.Laser` for
a laser or `vxl.devices.light.modulator.Modulator` for an AOTF line or an AOM. A box that several devices share is a
hub, and each dependent driver takes it as `hub` in its `init`. Keep vendor-specific types behind this interface so
the instrument sees only the Voxel device contract.

## Facts, streams, and commands

The driver exposes its public commands and properties through rigup's declarations: facts for values fixed while the
device is open, streams for values that change, and queries, actions, and failsafes for commands.
[Defining a device](../packages/rigup/index.md#defining-a-device) shows each declaration and how the controller reads
it.

Serialize access to controller resources that several devices share, and release the resources the driver owns in
`dispose()`; rigup calls this hook when the controller shuts down.

## Test without hardware

Run the hardware-independent checks from the workspace root:

```bash
uv sync --all-packages --all-groups
uv run ruff check drivers
uv run basedpyright drivers
uv run pytest drivers/tests
```

These checks cannot establish compatibility with a physical device or vendor runtime. A hardware validation names the
exact model, firmware, connection, and the operations it exercised. Low-level ASI Tiger command behavior is
documented beside its code, in `drivers/src/vxl_drivers/tigerhub/ops/README.md`.
