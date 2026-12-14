---
state: draft
---

# vxl-core

vxl-core is the instrument core of Voxel: the device interfaces and their simulations, the instruments and their
parts, and the record of each acquisition. Drivers ([vxl-drivers](../vxl-drivers/index.md)) and instrument kinds,
such as vxl-spim, depend on vxl-core only. It runs without the station, the lab or the web server, which are in
[vxl](../vxl/index.md).

An instrument saves each acquisition through an `AcquisitionRecorder`. The station's records are one recorder; a
test can give its own.

Install it from the workspace root:

```bash
uv sync --package vxl-core
```

`vxl_core` never imports `vxl`. `uv run lint-imports` checks it, and the drivers and instrument kinds with it.
