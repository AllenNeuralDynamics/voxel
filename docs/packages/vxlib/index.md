---
state: draft
---

# vxlib

vxlib holds the shared types and small runtime utilities that Voxel's packages use. Import each one from the module
that owns it; the package does not re-export them.

## Reactive values

`vxlib.reactivity` provides events, observable values, and computed state. `vxlib.coalescer` delivers pending updates
to one consumer, and can combine them while that consumer is busy.

## Images and transforms

`vxlib.imaging.writer` defines the contract that cameras and image writers share: the frame, its lease, progress, and
sizing. `vxlib.vector` provides `Transform`, which maps array indices to physical positions.

## Quantities, units, and calibration

`vxlib.units` holds numbers that keep the unit they were written in, such as `25 ms`, and saves them back the same
way. `vxlib.quantity` checks and converts typed values such as times and voltages. `vxlib.calibration` maps one scalar
to another with a polynomial or a piecewise-linear table, and says which solution to use when the inverse has more
than one.

## Schemas, problems, and undo

`vxlib.schema` holds schema helpers, `vxlib.issues` the problems and alerts that checks report, and `vxlib.history`
the undo history. Application and device code share all three.
