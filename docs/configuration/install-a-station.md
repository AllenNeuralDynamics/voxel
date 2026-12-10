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

## Set up the computer

`vxl setup` asks what this computer runs and writes `~/.voxel/voxel.yaml`, 1 file for the whole computer:

```bash
uv run vxl setup
```

It asks 1 question at a time and shows the file before it writes it. Run it again to change an answer: the file's
answers are the defaults, so Enter keeps them. Each question also has a flag, for scripts:

```bash
uv run vxl setup --station --station-name imaging-01 --no-input
```

A computer runs 1 of these:

- **A station**, optionally with the lab's settings next to it (`--lab`).
- **Device nodes** (`--nodes`) for a station on another computer. A node computer has no station and no lab.

`VOXEL_HOME` moves the whole folder, which holds `voxel.yaml`, `.env`, the instruments, and the records. Keys for
object stores go in `.env` in that folder or in a named AWS profile, never in `voxel.yaml`.

## Settings

`vxl setup edit` opens `voxel.yaml` in your editor, checks it when you close the editor, and shows the changes
before it saves them. A station with the lab's settings looks like this:

```yaml
schema_version: 1
id: 3f0c6a52-6d5e-4b8e-9a3c-1f2b7d9e4c10

machine:
  store: /data/voxel
  scratch: /scratch/voxel
  store_credentials:
    lab-s3: { kind: profile, name: imaging }

lab:
  name: Imaging Lab
  metadata:
    Brain sample: my_lab.metadata.BrainSampleMetadata
  stores:
    lab-s3:
      endpoint: https://s3.example.org
      roots: { Shared scans: imaging/scans }

station:
  name: imaging-01
```

- `machine` is this computer: where image data goes (`store`), where data waits before an upload (`scratch`), and
  the keys this computer uses for each object store. A store with no entry uses the standard AWS environment
  variables.
- `lab.stores` names S3-compatible object stores. Each `roots` entry gives operators a label for a bucket, or a
  bucket and prefix. A run takes the store's endpoint with it, so a node computer needs only its keys.
- `lab.metadata` adds metadata forms to the menu that operators fill in for a task, each from a metadata class. The
  station always offers the base form. A class that cannot be loaded is left out of the menu with a warning, and the
  station still starts.
- A metadata class also names the folders of a run. Its `run_folder` names the folder of each run under the storage
  root. It may use the instrument name, the start time, and the run's name, and it must use the start time so that
  each run gets its own folder. Its `task_folder` names the folders of each task inside the run's folder.

Check the file and every installed instrument with:

```bash
uv run vxl check
```

## Start it

```bash
uv run vxl start
```

`vxl start` checks every part first: ports, node addresses, and the web extra. If 1 part cannot start, nothing starts.
Then open [http://localhost:8000](http://localhost:8000). The port is `station.server.port` in `voxel.yaml`.
[Create an instrument](create-an-instrument.md) adds an instrument, and [First run](../overview/first-run.md) tries a
simulated instrument.
