---
state: draft
---

# vxl-instruments

vxl-instruments holds the instrument kinds: the classes that plan and run one kind of microscope on top of the vxl
instrument core. A rig selects its kind with its top-level `target`, such as `vxl_instruments.spim.Microscope`.

The SPIM kind plans tiled acquisitions over the stage and captures each tile by stepping or sweeping one axis. Its
templates ship in `vxl_instruments/spim/templates/`; [Create an instrument](../../configuration/create-an-instrument.md)
describes each one.
