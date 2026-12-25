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

Clone the repository, install the Python packages, and build the station app:

```bash
git clone https://github.com/AllenNeuralDynamics/voxel.git
cd voxel

uv sync
vp -C web install --frozen-lockfile
vp -C web/app run build
```

## Set up the computer

`vxl setup` asks what this computer runs and writes `~/.voxel/voxel.yaml`, 1 file for the whole computer:

```bash
uv run vxl setup
```

It asks 1 question at a time and shows the file before it writes it. Run it again to change an answer: the file's
answers are the defaults, so Enter keeps them. Each question also has a flag, for scripts:

```bash
uv run vxl setup --role station --station-name imaging-01 --no-input
```

The first question asks the 1 role of the computer (`--role`):

- **Station** (`--role station`) runs instruments. It has its own hub on the same computer (`--hub-name NAME`), or
  it joins the hub on another computer with a code from `vxl hub invite` (`--join CODE`).
- **Hub** (`--role hub`) joins stations and keeps the lab's records, for the stations of other computers. It is open
  to the lab network, so they can reach it.
- **Nodes** (`--role nodes`) run devices for a station on another computer.

Run `vxl setup` again to change the role. When a role goes away, its files stay in the Voxel home.

`VOXEL_HOME` moves the whole folder, which holds `voxel.yaml`, `.env`, the instruments, and the records. Keys for
object stores go in `.env` in that folder or in a named AWS profile, never in `voxel.yaml`.

## Settings

`vxl setup edit` opens `voxel.yaml` in your editor, checks it when you close the editor, and shows the changes
before it saves them. A station with its own hub looks like this:

```yaml
schema_version: 1

machine:
  id: frvk4bxh701wmqcf3fwt1pytn7
  store: /data/voxel
  scratch: /scratch/voxel
  store_credentials:
    lab-s3: { kind: profile, name: imaging }

station:
  name: imaging-01
  hub:
    name: Imaging Lab
```

- `machine.id` identifies this computer. Setup generates it once, including on a Hub. A Station uses the same ID
  for its records and Hub connection. If your file has a top-level `id`, move it under `machine` without changing
  the value.
- `machine` also holds where image data goes (`store`), where data waits before an upload (`scratch`), and
  the keys this computer uses for each object store. A store with no entry uses the standard AWS environment
  variables.
- `station.hub` is the station's own hub, with the lab's name. A station that joined a hub on another computer has
  that hub's address here: `hub: {address: http://hub-host:8000}`.
- A hub computer has `hub: {name: ...}` in place of `station`, and a node computer has `nodes`.

## The hub's records

The hub keeps the lab's records in `hub/records.sqlite3` in the Voxel home: its people, projects, experiments,
specimens, procedures, metadata types, folder layouts, and object stores. Only the hub's server writes them, so start
the hub with `vxl start` before you change them. Each station keeps a copy, and works on when the hub is out of reach.

- A metadata type is the form that operators fill in for each task. Write it as a Python class, save its JSON
  Schema with `python -m <module>`, and add it with `vxl hub import FILE.schema.json`. A changed file adds the
  type's next version. Each task's metadata follows the version that the instrument names.
- An object store has a name, an endpoint, and `roots`: each root gives operators a label for a bucket, or a bucket
  and prefix. A run takes the store's endpoint with it, so a node computer needs only its keys. Add one with
  `POST /api/stores`.
- A folder layout names the folders of a run. Its `run_folder` names the folder of each run under the storage root.
  It may use the instrument name, the start time, and the run's name, and it must use the start time so that each
  run gets its own folder. Its `task_folder` names the folders of each task inside the run's folder, and may use the
  task's specimen. Each project has a layout, and its experiments use it. Add one with `POST /api/folder-layouts`.
- `vxl hub export setup.yaml` writes the hub's setup to 1 file: its stores, people, metadata types, folder layouts and
  workflows. Give `--only stores` for 1 section, and `.json` for JSON. Edit the file, or take it to another hub, and
  add it with `vxl hub import setup.yaml`: it shows what it adds and changes, and asks first. It never deletes.

Check the file and every installed instrument with:

```bash
uv run vxl check
```

## Start it

```bash
uv run vxl start
```

`vxl start` checks every part first: the installed parts, ports, and node addresses. If 1 part cannot start, nothing
starts.
Then open [http://localhost:8000](http://localhost:8000). The port is `server.port` in `voxel.yaml`.

`vxl start` runs 2 processes. The station service controls the hardware and writes the records. It listens only on
`127.0.0.1:5600`, and only its server talks to it. The server faces every window. If the server stops, `vxl start`
starts it again, and a running acquisition goes on. The server takes no flags: it reads `voxel.yaml`. So it can also
run by itself, as `vxl-server`, such as from a system service. When a Voxel server of the same version runs already,
`vxl start` uses that one and starts none. Only 1 station runs on a computer: a second `vxl start` stops
before it touches the instrument. Ctrl-C stops the station and ends any acquisition that runs.
[Create an instrument](create-an-instrument.md) adds an instrument, and [First run](../overview/first-run.md) tries a
simulated instrument.
