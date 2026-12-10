---
state: draft
---

# Design Notes

These notes record technical choices that shape Voxel and the reasoning behind them.

## Model Microscopy Roles, Not Vendor APIs

Voxel defines common contracts for the capabilities an instrument needs, while drivers retain hardware-specific controls and constraints. A feature belongs in a shared contract when instrument behavior needs to rely on it across implementations, not simply because one device exposes it.

## Describe Instruments Instead of Hard-Coding Them

The [instrument configuration](../configuration/instrument-files.md) describes the stage, optical paths, and wiring.
Instruments with different devices and physical arrangements can use the same application.

## Build the Application from Focused Components

Voxel is delivered as a coherent operating application, but device control, instrument behavior, image writing, and acquisition records have distinct boundaries. Those boundaries allow components to be tested and reused without requiring every part of the application.

## Separate Description from Runtime Ownership

Configuration and persisted state describe hardware, defaults, and operator intent. Runtime components explicitly own opened devices, processes, subscriptions, workers, and storage resources so that startup, shutdown, and failure do not depend on hidden lifecycles.

## Reject Known Conflicts Before Operating Hardware

Voxel validates references, combinations, and constraints that can be checked from the declared instrument and imaging state before issuing hardware commands. This prevents internally inconsistent work, but does not claim to prove that a physical instrument is correctly assembled or safe to operate.

## Keep Device Control Consistent Across Placements

Instrument behavior uses the same device-control contract whether a driver runs in the application process, an isolated subprocess, or on another computer. Placement remains explicit because it still affects startup, ownership, latency, and failure behavior.

## Match Delivery Behavior to the Information

Commands and committed state require definite, ordered handling. The live view is more useful when stale frames can be replaced, while acquisition data needs bounded flow control so that processing and storage do not exhaust memory. Each path preserves the delivery behavior its information requires.

## Exercise Simulation Through the Same Application Path

Simulated devices use the same contracts and application workflows as physical devices. This makes it possible to exercise configuration, preview, and acquisition without maintaining a separate demonstration system, while leaving hardware-specific validation to the relevant physical instrument.
