---
state: draft
---

# Write a driver

A driver implements a Voxel device interface for a particular piece of hardware. The interface lives in
`core/src/vxl_core/devices/` and the physical driver in `drivers/src/vxl_drivers/`.

This guide uses the Micronix MMC-100 stage driver as a worked example.

## Implement a device operation

`MMCLinearAxis` subclasses `LinearAxis`. Its controller already exposes `move_to` and checks that
the requested position is within the axis limits. The driver supplies the method that sends the move to the hardware.

```python
def move_to(self, position: float) -> None:
    self.hub.command(self.axis_id, Cmd.MOVE_ABSOLUTE, self._to_mm(position))
```

Voxel positions are in micrometres for a linear axis. The MMC-100 accepts millimetres, so a request for 250 µm
sends 0.25 mm to the controller. [Micronix driver source](../../drivers/src/vxl_drivers/axes/mmc/_axis.py)

When implementing another device kind, look at how its base class calls the driver. For example,
`AreaCamera.grab_frame` checks the destination array and passes it to the driver's `_grab_frame(out)` to fill.

## Expose a device-specific property

The MMC-100 reports a firmware version when the axis opens. The driver stores it and exposes it with
`@fact` from `rigup.interface`.

```python
@property
@fact(label="Firmware Version")
def firmware_version(self) -> str:
    return self._firmware_version
```

Use `@stream` for a property such as axis status that rigup should poll for changes. Rigup reads both facts and
streams when the device opens, so each declared property must be readable on the models the driver supports.

For a new command, use `@query` for a read-only operation, `@action` for a change, or `@failsafe` for an operation
such as stopping motion that callers can invoke without arguments. [Rigup device declarations](../packages/rigup/index.md#defining-a-device)

## Connect the driver to a rig

In `rig.yaml`, `target` is the import path to the driver class. The keys under `init` match its constructor arguments.
MMC axes share one serial connection, so the rig defines a hub and passes it to each axis by name.

```yaml
devices:
  mmc:
    target: vxl_drivers.axes.mmc.MMCHub
    init:
      port: COM3
  stage_x:
    target: vxl_drivers.axes.mmc.MMCLinearAxis
    init:
      hub: mmc
      axis_id: 1
```

Rigup gives `stage_x` the `MMCHub` instance. The axis reserves address 1 and releases it in `dispose()`.
The hub serializes access to the bus and closes the port when the hub itself is disposed. A driver with its own
connection, such as the Thorlabs power meter, closes its own instrument resource. [Devices and nodes](../configuration/devices-and-nodes.md)

List the new target and its installation requirements in the [hardware index](../packages/vxl-drivers/index.md).
If the driver has a README, link the hardware name in its table row to that README.
If the driver needs a vendor Python package, declare its extra in `drivers/pyproject.toml`. List any native
runtime separately so a rig maintainer knows what to install on the machine connected to the device.

## Test the driver without hardware

The [MMC axis test](../../drivers/tests/axes/test_mmc_axis.py) runs the real driver against a fake hub and checks
the absolute position the driver requested.

```python
axis.move_to(250.0)
assert hub.sent[-1] == (Cmd.MOVE_ABSOLUTE, (pytest.approx(0.25),))
```

If the driver skips the unit conversion, the recorded target is 250 mm. The assertion expects 0.25 mm and catches
the error. Recording the command is enough here. Simulating stage motion in a fake SDK would add complexity
without testing the conversion any further.

Run the driver checks from the workspace root after [contributor setup](../../CONTRIBUTING.md#set-up).

```bash
uv run ruff check drivers
uv run basedpyright drivers
uv run pytest drivers/tests -m "not hardware"
```

When testing on hardware, record the model, firmware, connection, and operations exercised beside the driver.
