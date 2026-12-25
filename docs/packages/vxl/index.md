---
state: draft
---

# vxl

The `vxl` library provides device interfaces and simulations, instrument control, live preview and acquisition.
[Drivers](../vxl-drivers/index.md) and [SPIM instruments](../vxl-spim/index.md) build on these interfaces.
You can use the library directly from Python without installing [vxl-app](../vxl-app/index.md).

From the workspace root, run a Python script with only the library and its dependencies.

```bash
uv run --isolated --package vxl --no-dev python my_script.py
```

An instrument saves each revision through `vxl.acquisition.AcquisitionRecorder`. The Station supplies a
recorder, and tests can supply their own. The portable `Acquisition` model lives in [vxlib](../vxlib/index.md).
