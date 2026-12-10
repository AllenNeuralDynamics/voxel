<h1>
    <img src="voxel-logo.png" alt="Voxel Logo" width="40" height="40" align="center">
    Voxel
</h1>

**Control, coordinate, and acquire with light-sheet microscopes.**

Voxel is an application-first microscopy platform built from reusable Python components. It brings local and
distributed hardware under one control model, coordinates preview and acquisition workflows, streams datasets into
storage, and records operational history through a web interface.

> [!WARNING]
> Voxel is under active development. APIs and configuration schemas may change before the first stable release.

## Highlights

- **One instrument application** — operate a station through the Svelte web interface; use the unified CLI to
  configure and launch the station and its device nodes.
- **Local or distributed hardware** — [rigup](rigup/) presents in-process devices and devices hosted on remote nodes
  through the same typed asynchronous API.
- **Acquisition-aware state** — configure imaging profiles, optical routing, specimen metadata, traversal, and
  acquisition tasks as validated instrument state.
- **Streaming data and preview** — stream live frames during preview and acquisition, and write each acquisition
  as multiscale OME-Zarr.
- **Durable records** — retain acquisition manifests and structured operational logs in SQLite.
- **Hardware-free exploration** — run a complete simulated instrument before connecting physical devices.

## Quick start

[Install a station](docs/configuration/install-a-station.md) to set up Voxel and open the station app.
Then follow [First run](docs/overview/first-run.md) to acquire data with a simulated instrument.

## Read the docs

Browse the guides in [`docs/`](docs/). [Architecture](docs/development/architecture.md) explains how the
station, instrument, rigup, and records fit together. [Contributing](CONTRIBUTING.md) covers contributor setup,
checks, Git hooks, and [running the docs locally](CONTRIBUTING.md#work-on-the-docs).

## Workspace packages

Voxel is a uv workspace. The root `vxl` distribution provides instrument orchestration and the application
interfaces; the other distributions have narrower library boundaries.

| Package | Responsibility |
| --- | --- |
| [`vxl`](src/vxl/) | Instrument and station runtimes, records, device abstractions, CLI, and the web server |
| [`vxl-spim`](instruments/spim/) | SPIM acquisition planning, instrument control, and starter templates |
| [`rigup`](rigup/) | Typed local and network-transparent device control |
| [`vxl-drivers`](drivers/) | Implementations for supported cameras, stages, lasers, and related hardware |
| [`ome-zarr-writer`](omezarr/) | Streaming multiscale OME-Zarr writing |
| [`vxlib`](vxlib/) | Shared reactive primitives, schemas, and utilities |
| [`web/station`](web/station/) | The station's SvelteKit app, compiled into `vxl.web.station` package data |
| [`web/docs`](web/docs/) | The documentation site, built from [`docs/`](docs/) |
| [`web/kit`](web/kit/) | Shared Svelte UI kit used by the web apps |

The non-published [`bench`](bench/) workspace contains OME-Zarr performance and behavior benchmarks.

## Feedback and license

Voxel is developed at the [Allen Institute for Neural Dynamics](https://alleninstitute.org/division/neural-dynamics/).
Questions, bug reports, and feature proposals are welcome through
[GitHub Issues](https://github.com/AllenNeuralDynamics/voxel/issues).

Voxel is distributed under the [MIT License](LICENSE).
