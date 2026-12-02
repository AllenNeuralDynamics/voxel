---
state: draft
---

# vxl

vxl is Voxel's main package. It holds the instrument core and the device interfaces that kinds and drivers build on,
the station service with its acquisition records, the `vxl` command, and, with the `web` extra, the server and the
built station app.

Install it from the workspace root with the station's web interface:

```bash
uv sync --all-packages --extra web
```

The rest of these docs describe what vxl does. [Concepts](../../overview/concepts.md) introduces its model, and
[Architecture](../../development/architecture.md) shows how its parts fit together.
