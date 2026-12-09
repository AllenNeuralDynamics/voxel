---
state: draft
---

# First run

Try the simulated microscope to see how Voxel separates the hardware description from the work an operator saves.
This example uses the shipped `z-step.yaml` template. Its camera, stage, lights, and signal generator run in software.

## Create the simulated instrument

After [initializing the station](../configuration/install-a-station.md#initialize-the-station), create `demo`
from the repository root. If the station is already running, use a second terminal.

```bash
uv run vxl instrument create demo --template vxl_spim/z-step
```

## Open it and save an edit

If the station is stopped, [start it](../configuration/install-a-station.md#start-it). Open **demo** in the
station app. The station checks the files before opening devices, then checks the devices it opened.
A station has one open instrument at a time.

In **Profiles**, open **GFP** and change its label to **GFP demo**. Close and reopen the instrument. The new label
comes back, while the profile ID stays `gfp`.

## Add a task

On the **Run** page, choose **Add task**, name it `demo-region`, set a small region, and select the GFP
profile.

## Run it

On the **Run** page, check the plan for the [`demo-region` task](#add-a-task) and start a run with local
storage. Voxel checks that the plan shown in the app still matches what it is about to run. If the plan changed,
review the updated plan before starting again.

## Find the data

When the run finishes, find its record and images as shown in [Run history and data](../usage/run-history-and-data.md).

[Concepts](concepts.md) explains what each step did. [Architecture](../development/architecture.md) shows the
processes involved.
