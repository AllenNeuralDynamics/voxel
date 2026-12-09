---
state: draft
---

# vxl-spim

Set `target: vxl_spim.Microscope` in `rig.yaml` to run a SPIM instrument. It plans tiled acquisitions over the
stage and captures each tile by stepping or sweeping one axis.

Run `vxl instrument templates` to list the bundled templates, including `vxl_spim/z-step`.
[Create an instrument](../../configuration/create-an-instrument.md) describes each template.
