---
state: draft
---

# Architecture

The [station app](../overview/first-run.md) shows the open microscope, sends operator actions, and receives updates and live frames.
The station service owns the instrument, while a separate server connects the browser to that service.

```text
Station app
    ↕ requests and feed
Server
    ↕ station operations and feed
Station service
    ├── Instrument ──► rigup handles ──► devices
    └── Records ──► SQLite and run record files

Cameras ──► image writers ──► OME-Zarr datasets
```

- The **station service** discovers instrument folders and owns at most one open instrument session. The
  **instrument** opens its devices, accepts state edits, and coordinates preview and acquisition. A kind such as
  SPIM supplies its own planner and capture loop.
- **rigup** gives the instrument the same device handle interface for local drivers, subprocesses, and remote
  nodes.
- **Records** keeps acquisition history in SQLite and writes a copy of each run's record beside its data.
  Camera writers produce the image datasets separately. The [acquisition record](../overview/concepts.md#acquisitions) connects the
  two.

The server passes operator requests to the station service and carries its updates to clients. The CLI sets up
and starts the station. It can also start a device node on another computer.
