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

## Try the simulated microscope

Voxel currently requires Python 3.13+, [uv](https://docs.astral.sh/uv/), and
[Vite+](https://viteplus.dev/) for building the web interface.

```bash
git clone https://github.com/AllenNeuralDynamics/voxel.git
cd voxel

uv sync --all-packages --extra web
vp -C web install --frozen-lockfile
vp -C web/station build

uv run vxl station init --name my-microscope
uv run vxl station start
```

Open [http://localhost:8000](http://localhost:8000). Instruments are folders under `~/.voxel/instruments/`; starter
templates, including simulated ones, ship in
[`instruments/src/vxl_instruments/spim/templates/`](instruments/src/vxl_instruments/spim/templates/).

Station initialization is a one-time operation that writes `~/.voxel/station.yaml`. Remote device nodes do not need
a station configuration; they use an optional `~/.voxel/system.yaml`, `VOXEL_*` environment variables, or defaults.

Voxel's files live in one folder, `~/.voxel`. It holds the station settings, your instruments and the acquisition
records, and by default image data is written there too.

| Environment variable | Moves | Default |
| --- | --- | --- |
| `VOXEL_HOME` | The whole folder | `~/.voxel` |
| `VOXEL_STORE` | Image data | `~/.voxel/store` |
| `VOXEL_SCRATCH` | Data staged here before upload to an object store | `~/.voxel/scratch` |

## Instruments

The application is built around a reusable `Instrument` (`vxl.instrument`); instrument kinds such as SPIM
(`vxl_instruments.spim`) subclass it. An instrument folder, `<name>.voxel`, holds `rig.yaml`, the hardware
definition; `default.yaml`, the configured defaults; and `state.json`, the current operator-editable state. A
`Station` opens 1 instrument at a time.

## How Voxel fits together

```mermaid
flowchart TD
    interfaces["Web · CLI"] --> station["Station<br/>application lifecycle and live state"]
    station -->|opens and supervises| instrument["Instrument<br/>hardware and acquisition behavior"]
    station -->|provides| records["Records<br/>SQLite acquisitions and logs"]
    instrument -->|records lifecycle| records
    instrument -->|controls through| rigup["rigup device handles"]
    rigup --> local["local devices"]
    rigup --> remote["remote nodes"]
    instrument -->|writes images| data["OME-Zarr datasets<br/>configured storage"]
```

- **Instrument** owns opened hardware, persisted acquisition state, preview, and acquisition behavior.
- **Station** owns application lifecycle for at most one active instrument session and publishes complete state and
  preview streams to application interfaces.
- **Records** (`vxl.records`) store acquisition metadata and logs. Image data is written separately as OME-Zarr
  datasets to configured storage.

## Workspace packages

Voxel is a uv workspace. The root `vxl` distribution provides microscope orchestration and the application
interfaces; the other distributions have narrower library boundaries.

| Package | Responsibility |
| --- | --- |
| [`vxl`](src/vxl/) | Instrument and station runtimes, records, device abstractions, CLI, and the web server |
| [`vxl-instruments`](instruments/) | Instrument kinds, such as SPIM, and their starter templates |
| [`rigup`](rigup/) | Typed local and network-transparent device control |
| [`vxl-drivers`](drivers/) | Implementations for supported cameras, stages, lasers, and related hardware |
| [`ome-zarr-writer`](omezarr/) | Streaming multiscale OME-Zarr writing |
| [`vxlib`](vxlib/) | Shared reactive primitives, schemas, and utilities |
| [`web/station`](web/station/) | The station's SvelteKit app, compiled into `vxl.web.station` package data |
| [`web/kit`](web/kit/) | Shared Svelte UI kit used by the web apps |

The non-published [`bench`](bench/) workspace contains OME-Zarr performance and behavior benchmarks.

## Development

Choose only the application extras needed for your work, or install the complete environment:

```bash
uv sync --all-packages --all-extras --all-groups
vp -C web install --frozen-lockfile
uvx pre-commit install
```

Run the repository checks directly with:

```bash
uv run ruff check
uv run ruff format --check
uv run basedpyright
uv run pytest
vp -C web run -r check
```

For frontend development, run `vp -C web/station dev` beside `uv run vxl station start`. Build the frontend and Python
release artifacts together with `uv run scripts/build.py`.

Package-specific boundaries and workflows are documented in their respective READMEs. Types and docstrings remain
the source of truth for individual APIs.

## Feedback and license

Voxel is developed at the [Allen Institute for Neural Dynamics](https://alleninstitute.org/division/neural-dynamics/).
Questions, bug reports, and feature proposals are welcome through
[GitHub Issues](https://github.com/AllenNeuralDynamics/voxel/issues).

Voxel is distributed under the [MIT License](LICENSE).
