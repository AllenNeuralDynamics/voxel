---
state: draft
---

# Concepts

The [first run](first-run.md) creates an instrument, saves an edit, plans a task, and runs it. This page explains
what each of those steps touched: the instrument's files, its profiles and tasks, and the record of a run.

## Instruments

An instrument is a folder of three files. Voxel keeps the hardware description apart from the work an operator saves.

| File | What it owns |
| --- | --- |
| [`rig.yaml`](../configuration/instrument-files.md) | The instrument's identity, kind, devices, stage, optics, and wiring. Voxel writes only its `id`, at the first open of a rig that has none. |
| `default.yaml` | The starting profiles and other defaults, such as the region overlap for new SPIM tasks. Saving the defaults rewrites it and keeps a copy in `backups/`. |
| `state.json` | The operator's saved settings and plan. Voxel writes it at the first saved edit. |

Until that first save, an open instrument runs on its defaults, held in memory. On later opens, Voxel loads the saved
state and checks it against the rig. Live readings such as stage position and camera frames come from the open
devices, never from the files.

## Profiles and tasks

A profile groups the settings that make one imaging setup work. A task says where to image and which profiles to use.

In the `z-step` template, the `gfp` profile contains a `gfp` channel. That channel maps the device named `camera` to
`laser_488`. The profile also selects an emission filter, sets light powers, and defines a timeline for the signal
generator. For this SPIM instrument, the profile's spacing sets the distance between frames.

A task refers to its profiles by ID, so renaming the profile's label to **GFP demo** leaves the task intact. Voxel uses
the camera's footprint and the task's overlap to lay out the captures, and the plan on the map shows where they will
land. Each planned volume uses one profile at one stop.

`default.yaml` seeds the state before the first save. It also supplies settings that new tasks inherit, such as tile
overlap and order. The tasks themselves, with their specimen metadata, belong to the operator's plan in `state.json`.

## Acquisitions

Starting a run freezes the instrument configuration and state, including each task's metadata, into an acquisition
record. The record lists one visit per planned volume. Each visit names its task and profile and lists its images by
channel and camera; in the first run, the image from `camera` is under `gfp`.

During the run, the instrument applies each visit's profile, moves to the planned position, and coordinates capture
with the stage and signal generator. Each camera's writer saves its own frames. The record tracks which visits
finished, where their images were written, and whether any frames were missing or dropped. An edit made after the run
changes the instrument's saved state; the record keeps the snapshot the run started with.

[Run history and data](../usage/run-history-and-data.md) shows where the record and images are on disk.
