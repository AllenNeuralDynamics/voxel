# vxlib

Shared types and small runtime utilities used by Voxel packages: reactive values, image-writer contracts and
transforms, quantities and units, schemas, problems, undo history, and the look of the command line (`vxlib.cli`).
Import from the module that owns the API. Voxel-specific models live in `vxlib.domain`. The other modules
stay independent of that package so libraries such as RigUp and the OME-Zarr writer can use them directly.

[vxlib in the Voxel docs](https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/packages/vxlib/index.md) lists
each module.

vxlib is part of the [Voxel](../) project and is available under its [MIT license](../LICENSE).
