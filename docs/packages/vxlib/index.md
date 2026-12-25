---
state: draft
---

# vxlib

vxlib holds the shared types and small runtime utilities that Voxel's packages use. Import each one from the module
that owns it; the package does not re-export them.

## Reactive values

`vxlib.reactivity` provides events, observable values, and computed state. `vxlib.asyncio.Coalescer` delivers pending updates
to one consumer, and can combine them while that consumer is busy.

## Images and transforms

`vxlib.imaging` defines pixel types, frame ranges, stage positions and `Transform`, which maps array indices to
physical positions. Install `vxlib[numeric]` for NumPy pixel types and `Transform.matrix`.
`vxlib.writer` defines the writer interface, frame leases, progress and sizing. `vxlib.s3` describes how to
connect to an object store. Both cameras and standalone writers can use these modules.

## Files

`vxlib.files` reads YAML with checks, changes it with only the changed lines rewritten (comments and alignment
stay), and writes files whole. SQLite files are in `vxlib.sqlite`.

## Units and calibration

`vxlib.units` holds numbers that keep the unit they were written in, such as `25 ms`, and saves them back the same
way. `vxlib.calibration` maps one scalar to another with a polynomial or a piecewise-linear table, and says which
solution to use when the inverse has more than one. It needs `vxlib[numeric]`.

## Schemas, problems, and undo

`vxlib.schema` holds schema helpers, `vxlib.issues` the problems and alerts that checks report, and `vxlib.history`
the undo history. Application and device code share all three.

## What the instrument core and the app share

`vxlib.domain` holds Voxel-specific models. The Hub can read these models without installing the instrument core.
Top-level modules stay independent of the domain package.

- `vxlib.domain.acquisition` defines the portable acquisition record and derives reports from visits and images.
- `vxlib.domain.metadata` defines lab metadata schemas, sample selections and operators. The Hub owns the
  procedure records in `vxl_app.hub.procedures`.
- `vxlib.domain.storage` describes folder layouts, storage requests and image locations.
- `vxlib.domain.inspection` holds instrument folder inspection results.

`vxlib.domain.machine` gives the Voxel home, its folders and the `machine` section of `voxel.yaml`. A writer records
`machine.id` as `computer_id` on local image paths. Without a configuration file, standalone Python uses the
default folders and leaves the ID unset.
`vxlib.issues` also holds the errors of a request that a person can act on, such as `RejectedError`.
`vxlib.lifecycle` ends a program when the program that started it ends.

## The command line

`vxlib.cli` is the look and the questions of Voxel's command-line programs: `vxl` and the drivers' tools. `cli.App`
makes a program with Voxel's `--help` pages, its mark and its version. It needs the `cli` extra, `vxlib[cli]`.
