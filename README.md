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

- **One microscope application** — operate a station through the Svelte web interface; use the unified CLI to
  configure and launch the station and its device nodes.
- **Local or distributed hardware** — [rigup](rigup/) presents in-process devices and devices hosted on remote nodes
  through the same typed asynchronous API.
- **Acquisition-aware state** — configure imaging profiles, optical routing, specimen metadata, traversal, and
  acquisition tasks as validated instrument state.
- **Streaming data and preview** — deliver live preview frames while writing multiscale OME-Zarr acquisitions.
- **Durable records** — retain acquisition manifests and structured operational logs in SQLite.
- **Hardware-free exploration** — run a complete simulated microscope before connecting physical devices.

## Quick start

Voxel requires Python 3.13+, [uv](https://docs.astral.sh/uv/), and [pnpm](https://pnpm.io/) 12 for the web apps.
With [Vite+](https://viteplus.dev/) installed, `vp` works wherever these commands say `pnpm`.

```bash
git clone https://github.com/AllenNeuralDynamics/voxel.git
cd voxel

uv sync --all-packages --extra web
pnpm -C web install --frozen-lockfile
pnpm -C web/station build

uv run vxl station init my-microscope
uv run vxl instrument create demo --template vxl_spim/z-step
uv run vxl station start
```

Open [http://localhost:8000](http://localhost:8000) and open **demo**, a simulated microscope. Voxel keeps its
station settings, instruments, and records in `~/.voxel`; `uv run vxl instrument templates` lists the templates an
instrument can start from.

## Read the docs

The documentation is written in [`docs/`](docs/) and served by the docs app in [`web/docs`](web/docs/). After the
install steps above, run it with live reload:

```bash
pnpm -C web/docs dev
```

Then open [http://localhost:4539](http://localhost:4539). To check the built site, which leaves out draft pages:

```bash
pnpm -C web/docs build
pnpm -C web/docs preview
```

The built site serves at [http://localhost:3428](http://localhost:3428). The docs app generates CLI, configuration,
and package API references at startup. Run `uv run --group docs scripts/generate_docs.py` to regenerate them.

Good places to start:

- [First run](docs/overview/first-run.md) walks through the simulated microscope.
- [Install a station](docs/configuration/install-a-station.md) covers requirements and where Voxel keeps its files.
- [Architecture](docs/development/architecture.md) shows how the station, instrument, rigup, and records fit together.
- [Contributing](docs/development/contributing.md) lists the setup, checks, and hooks.

## Workspace packages

Voxel is a uv workspace. The root `vxl` distribution provides microscope orchestration and the application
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
