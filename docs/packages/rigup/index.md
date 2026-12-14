---
state: draft
---

# rigup

rigup gives an application one way to control Python hardware drivers, whether they run beside the application, in a managed subprocess, or on another computer. Voxel uses it below the hardware abstraction layer; rigup controls devices but does not decide what role they play in a microscope.

> rigup is under active development. Its public API and wire protocol may change before the first stable release.

## The Basic Model

A `Rig` is a configured collection of devices. Opening it constructs or connects to those devices and exposes a `DeviceHandle` for each one. Closing it releases the devices and any subprocesses or connections it owns.

```text
RigConfig ──► Rig ──► DeviceHandle ──► Device
                open                 hardware driver
                close
```

The parts have narrow responsibilities:

| Part               | Responsibility                                                         |
| ------------------ | ---------------------------------------------------------------------- |
| `Device`           | Synchronous code that talks to hardware                                |
| `DeviceController` | Discovers the public interface, serializes calls, publishes streams    |
| Adapter            | The common asynchronous operation, property, and subscription contract |
| `DeviceHandle`     | Asynchronous API used by the application                               |
| `Rig`              | Builds devices across placements and owns their lifecycle              |

Application code works through handles rather than calling drivers directly. This keeps the calling API unchanged when a driver moves to another process or computer. A few guarantees follow from this model:

- The same calls control in-process, subprocess, and remote devices.
- Operations, properties, constraints, and presentation metadata come from the driver and are represented by validated models.
- Each device has one thread, from the moment it is built: its constructor, its config defaults and every later call run there. A synchronous driver call runs to completion on it; an async driver operation can let other calls run while it waits.
- Streamed observations update one cache of the latest successful values, shared by typed handle views and subscribers.
- After `Rig.open()`, callers can use the devices that built and inspect the problems of the others by device ID.

## Defining a Device

A driver subclasses `Device` and names its kind in the class line. Only properties declared with `@fact` or `@stream` and methods declared with `@query`, `@action`, or `@failsafe` become part of its public interface. `@number`, `@integer`, and `@choice` add limits: every write is fitted to them, and every read carries them, such as `laser.power.maximum`.

```python
from rigup.device import Device
from rigup.interface import action, fact, number, stream


class Laser(Device, kind="laser"):
    def __init__(self, device_id: str) -> None:
        super().__init__(device_id)
        self._power = 0.0
        self._enabled = False

    @property
    @fact(units="nm")
    def wavelength(self) -> float:
        return 488.0

    @number(minimum=0.0, maximum=100.0, step=0.1)
    @stream("fast", label="Power", units="mW")
    def power(self) -> float:
        return self._power

    @power.setter
    def power(self, value: float) -> None:
        self._power = value

    @action(label="Enable")
    def enable(self) -> None:
        self._enabled = True
```

Every exposed property is either a fact or a stream:

| Declaration | Value                               | How the controller reads it                                                  |
| ----------- | ----------------------------------- | ---------------------------------------------------------------------------- |
| `@fact`     | Constant while the device is open   | Once; a fact cannot have a setter                                            |
| `@stream`   | Can change                          | Polled at its tier's rate (`"fast"`, `"normal"` by default, or `"slow"`); changed observations are published |

Every property is read once when its device is built, so a handle's cache is complete from the start; a device with a property that cannot be read fails to build. The rates belong to the controller: its class line can set them for a device kind, and a rig config's `streaming:` can set them for one device. Streams suit live telemetry, not events that need lossless delivery.

If a move waits in a blocking SDK call, a stop request on the same device waits too. If the move awaits a future that suspends it, the device thread can service the stop before the move resumes; protect shared state that must stay consistent across that wait. Vendor callbacks that arrive on another thread can use `Device.call_soon()` to schedule work on the device thread.

A class is checked when it is defined, and all of its problems are reported at once. A driver keeps its base's operation arguments and intents, does not describe a base's property again or hide it, and every operation must describe itself as JSON Schema. `rigup/examples/simulated_rig.py` in the repository runs every feature on simulated devices.

## Configuring a Rig

`RigConfig` is a Pydantic model; an application may construct it directly or validate configuration loaded from YAML or another source. Each device has a unique identifier and an import path to its driver. Constructor arguments belong under `init`; values applied after construction belong under `defaults`.

```yaml
devices:
  laser_488:
    target: my_drivers.Laser
    init:
      port: COM3
    defaults:
      power: 5.0
```

Top-level devices run in the application process. Devices placed under a node run elsewhere:

```yaml
nodes:
  camera_process:
    kind: subprocess
    devices:
      camera_1:
        target: my_drivers.Camera

  motion_host:
    kind: remote
    address: tcp://192.168.1.20:5555
    devices:
      stage:
        target: my_drivers.Stage
```

| Placement  | Who starts it                                          | Communication                                   |
| ---------- | ------------------------------------------------------ | ----------------------------------------------- |
| Local      | `Rig` constructs and closes the device in its process  | Direct calls through an adapter; no serialization |
| Subprocess | `Rig` starts and stops the process                     | ZeroMQ over a temporary IPC endpoint by default |
| Remote     | The remote computer supervises its node; the rig claims it while open | ZeroMQ over the configured TCP or IPC endpoints |

Placement is explicit because it affects failure, latency, and resource access. It does not require a different handle API. If `kind` is omitted, no address or a local-only address selects `subprocess`, and a non-local TCP address selects `remote`; an explicit `kind` always wins. `RigConfig.all_devices` gives every device of the rig, in each process.

### Parts

A part has no driver: it is a `Part` model that holds facts, such as the band of a filter, and it runs in no process. A part entry is the part's own fields; `target` names its class when it is not `rigup.Part`.

```yaml
parts:
  combiner: {kind: combiner}
  BP525: {target: my_parts.Filter, band: [500, 550]}

devices:
  filter_wheel:
    target: my_drivers.FilterWheel
    init: {slots: {"0": BP525}}
```

A part is made when the file is read, so a wrong value is reported at its field, such as `parts.BP525.band`. Each process receives every part of the rig when it builds its devices.

### Names and References

Device and part UIDs and node IDs use only ASCII letters, digits, `_`, and `-`. A UID is unique across all devices and parts of the rig. An `init` value may name a part, or another device in the same process, by UID; rigup passes the part or the built device. Independent targets within a dependency layer can initialize in parallel, while devices that share a target class initialize sequentially to protect SDKs with shared process state.

A device or part entry may also hold `details`, information for people. rigup does not read it, and a built device does not receive it.

## Commands and Properties

A driver declares operations and properties. Queries read a device, actions change it, and failsafes remain available if it faults. Facts describe values fixed while a device is open. Streams describe values that can change. rigup uses these declarations to validate requests and hand them to the device controller.

Using a rig is asynchronous even when the underlying driver is synchronous. This example assumes the configured laser driver exposes an `enable` action and a writable `power` property.

```python
from vxlib.issues import RemoteError

rig = Rig(config)

try:
    await rig.open()
    if problem := rig.build_errors.get("laser_488"):
        raise RuntimeError(problem.msg) from RemoteError(problem.cause)
    laser = rig.devices["laser_488"]
    await laser.call("enable")
    (await laser.props.set(power=12.5)).unwrap()
    power = await laser.props.get_value("power")
finally:
    await rig.close()
```

Put `open()` inside the `try`. rigup opens the nodes before building devices. If a node fails to open, the exception reaches the caller and earlier nodes can still be open. If a device reports a build problem, `open()` can return with usable handles in `rig.devices` and diagnostics in `rig.build_errors`. Inspect those before closing the rig, which clears both. A problem's `msg` says what failed, and its `cause` is the chain of the error behind it: raise it `from` a `RemoteError` of that chain, so the traceback keeps it. A device that fails a request makes `unwrap()` raise a `RemoteError` with the device's chain.

`DeviceHandle.call()` returns the operation's value and raises when the operation fails. `execute()`, batched operations, and property operations return `Result` models when the caller needs per-operation error handling.

Successful property reads, writes, and stream observations enter `handle.props.cache`. Applications can read that cache or subscribe to `handle.props` for complete snapshots without polling the driver themselves. Typed handle subclasses can add device-specific methods, and `handle.props.view(name, parser)` gives them one parsed, subscribable property, while retaining the same local and remote behavior.

## Composed Devices

A device that receives other devices through `init` borrows them: rigup owns their lifecycle. A call from the composed device to a device it was given runs on the given device's thread and waits for it; calls from a thread that belongs to no device are refused. A constructor may call the devices it was given, as a laser reserves its slot on a hub; the call runs on the given device's thread like any other. Shared hardware locks can serialize transactions, but they do not coordinate a composition's saved settings with direct writes to its components.

A node closes devices in the reverse of the order it built them, so a composition closes before the components it was given.

## Coordinating Operations and Activities

An `ActivityScheduler` runs one outer operation at a time. Activities can continue between operations and can run alongside each other when they require different resources. A resource can be a device ID or an application value, such as the current profile. Device handles bypass the scheduler, so the application must route work that uses these resources through it.

For example, an instrument kind can implement an overview scan that reserves a camera and stage. Its scan code acquires tiles and adds them to its map, and the scheduler publishes progress and tracks the reservation. Here the instrument supplies `acquire_and_map` for one tile and `stop_scan`, which stops the work and waits for it to finish during shutdown.

```python
from collections.abc import Awaitable, Callable

from rigup.activity import ActivityInfo, ActivityScheduler


class OverviewProgress(ActivityInfo):
    kind: str = "overview"
    tiles_done: int = 0


async def overview(
    scheduler: ActivityScheduler,
    tiles: range,
    acquire_and_map: Callable[[int], Awaitable[None]],
    stop_scan: Callable[[], Awaitable[None]],
) -> None:
    async with scheduler.run("starting overview", requires=()):
        scan = await scheduler.start(OverviewProgress(), requires={"camera", "stage"}, stop=stop_scan)
    try:
        for count, tile in enumerate(tiles, start=1):
            await acquire_and_map(tile)
            await scan.update(OverviewProgress(tiles_done=count))
    finally:
        await scan.end()
```

While the scan is registered, an operation that requires the stage raises `ActivityBusyError` before its body runs, and an operation that uses only an unrelated resource can proceed. On normal completion, `end()` releases the reservation. During shutdown, `stop_all()` calls the supplied stop callback and then ends the activity.

For work that can resume, such as a preview, supply a `restart` async context manager: its entry stops the old activity, and its clean exit starts the replacement. An operation that uses `run(..., restart=False)` leaves restartable activities running. Conflicts with an activity that has no restart callback still raise.

## Running a Remote Node

Start the daemon on the device host with the node ID that the controlling rig declares:

```bash
rigup node start motion_host --address tcp://0.0.0.0:5555
```

The TCP request endpoint uses the configured port and the stream endpoint uses the next port, so this example needs ports `5555` and `5556` available on a trusted network. The controlling rig sends the device build configuration after it connects. A claim and release handshake prevents two rigs from controlling the daemon at once, but the current transport provides no authentication or encryption.

Requests, responses, and notifications travel over a reliable DEALER/ROUTER channel as JSON. High-rate streams and node logs travel separately over a lossy PUB/SUB channel, so they cannot hold back hardware operations; typed broadcasts use MessagePack by default, and raw streams carry bytes. Node logs are forwarded into the controlling process's Python logging. Application code uses handles rather than building protocol frames.

## Known Limitations

- Node log records sent right after a node opens can be lost: the broadcast channel drops messages until the subscription reaches the node.
- A remote node that dies is noticed only when a call times out. A subprocess node is noticed at once.
- After a write such as `laser.power = 5.0`, a type checker treats `laser.power` as the written value, so `laser.power.maximum` needs a fresh read to type check.

## rigup Inside Voxel

Voxel's [instrument configuration](../../configuration/instrument-files.md) adds a stage map, an optical graph, and
signal wiring to the rig's devices and parts. `HAL` opens the rig and checks that each device can do the job the
configuration assigns it. The instrument then uses those handles for preview and acquisition.

```text
rig.yaml
       │
       ▼
      HAL
       │
       ▼
   rigup.Rig
       │
       ▼
DeviceHandles
```

This separation keeps rigup useful outside microscopy while allowing Voxel to describe a camera as part of a detection path rather than merely as a reachable device. Device implementations for Voxel live in [vxl-drivers](../vxl-drivers/index.md) or beside Voxel's vendor-neutral device interfaces; rigup itself stays independent of microscope acquisition and user-interface concerns.
