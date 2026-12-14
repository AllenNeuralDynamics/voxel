---
state: draft
---

# vxl

vxl is Voxel's main package and the whole install: the station service with its acquisition records, the lab's
records, the `vxl` command, the server and the built station app. The instruments that it runs are built on
[vxl-core](../vxl-core/index.md).

Install it from the workspace root:

```bash
uv sync --all-packages
```

The rest of these docs describe what vxl does. [Concepts](../../overview/concepts.md) introduces its model, and
[Architecture](../../development/architecture.md) shows how its parts fit together.
