---
state: draft
---

# Install a station

A station is the computer that runs the Voxel service and serves the station app. It keeps its settings, its
instruments, and its acquisition records in one folder, `~/.voxel`.

## Requirements

Install Python 3.13 or later and [uv](https://docs.astral.sh/uv/). The web build commands below use
[Vite+](https://viteplus.dev/). You can also run them with the pnpm version pinned in `web/package.json`.

## Install Voxel

Clone the repository, install the Python packages with the web extra, and build the station app:

```bash
git clone https://github.com/AllenNeuralDynamics/voxel.git
cd voxel

uv sync --all-packages --extra web
vp -C web install --frozen-lockfile
vp -C web/station build
```

## Initialize the station

Initializing is a one-time step that writes `~/.voxel/station.yaml` with the station's name and a new ID:

```bash
uv run vxl station init my-microscope
```

A computer that only hosts remote device nodes needs no station. It reads an optional `~/.voxel/system.yaml`,
`VOXEL_*` environment variables, or the defaults.

These environment variables move parts of the Voxel folder:

| Environment variable | Moves | Default |
| --- | --- | --- |
| `VOXEL_HOME` | The whole folder | `~/.voxel` |
| `VOXEL_STORE` | Image data | `~/.voxel/store` |
| `VOXEL_SCRATCH` | Data staged here before upload to an object store | `~/.voxel/scratch` |

## Station settings

`station.yaml` starts with the station's name and ID and the local `store` and `scratch` folders. Edit it to change
where runs are written and what operators can choose when they start one:

```yaml
name: my-microscope
id: 3f0c6a52-6d5e-4b8e-9a3c-1f2b7d9e4c10
store: /data/voxel
scratch: /scratch/voxel

remotes:
  lab-s3:
    connection:
      endpoint: https://s3.example.org
      credentials: { kind: environment }
    roots: { Shared scans: imaging/scans }

run_folder: "{__instrument__}_{__start_time__}_{__acquisition__}"

metadata_schemas:
  Brain sample: my_lab.metadata.BrainSampleMetadata
```

- `remotes` names S3-compatible object stores. Each `roots` entry gives operators a label for a bucket or a
  bucket and prefix. `credentials` says where Voxel finds the keys, such as the standard AWS environment variables or
  a named AWS profile; the file never holds the keys themselves.
- `run_folder` names the folder of each run under the storage root. It may use the instrument name, the start time,
  and the run's name, and it must use the start time so that each run gets its own folder.
- `metadata_schemas` adds metadata forms to the menu that operators fill in for a task, each from a metadata class.
  The station always offers the base form. A class that cannot be loaded is left out of the menu with a warning, and
  the station still starts.

Check the settings and every installed instrument with:

```bash
uv run vxl station check
```

## Start it

```bash
uv run vxl station start
```

Then open [http://localhost:8000](http://localhost:8000). The port is `server.port` in `station.yaml`.
[Create an instrument](create-an-instrument.md) adds an instrument, and [First run](../overview/first-run.md) tries a
simulated microscope.
