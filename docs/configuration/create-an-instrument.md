---
state: draft
---

# Create an instrument

An instrument starts from a template: a `rig.yaml` and its defaults for one kind of instrument. `vxl instrument add`
asks for a name and lists the templates that come with Voxel. Flags give the same answers:

```bash
uv run vxl instrument add
uv run vxl instrument add demo --from vxl_spim/z-step
```

The name may use letters, digits, `_` and `-`, and must not be taken. Adding writes the instrument's folder under
the station's `instruments/` directory, normally `~/.voxel/instruments/demo.voxel/`, and gives the instrument its
own ID. A name such as `vxl_spim/z-step` loads `templates/z-step.yaml` from the installed Python package
`vxl_spim`. `--from` also takes one of your instruments, to copy it, or the path of your own template file, which
holds a `rig` and a `default`.

## Pick a template

Every template except `exaspim-v1` runs on simulated drivers, so it opens on any computer. To run one on real
hardware, change each device's `target` to its driver.

| Template | What it describes |
| --- | --- |
| `vxl_spim/z-step` | A light sheet with one camera. Z steps between frames, and the signal generator's clock sets the rhythm. |
| `vxl_spim/z-sweep` | The same bench, with Z moving without stopping and pulsing once per frame spacing. |
| `vxl_spim/x-sweep-oblique` | An open-top light sheet: the objectives sit below a glass plate at 45°, and X sweeps each strip. |
| `vxl_spim/z-step-4-cameras` | Eight lasers and four cameras behind a splitter, all in the station's process. |
| `vxl_spim/z-step-4-nodes` | The four-camera bench with each camera in its own node, as on a rig with one computer per camera. |
| `vxl_spim/exaspim-v1` | A real exaSPIM bench. It names real drivers, so it opens only on the hardware it describes. |

Each template starts with comments that walk through its parts, which makes it a good place to read a working
`rig.yaml` from top to bottom.

## Write the files by hand

An instrument is a folder that holds two plain YAML files, so you can also write it yourself. Make the folder
`~/.voxel/instruments/<name>.voxel/`, and put a `rig.yaml` and a `default.yaml` in it. The folder's name is the
instrument's name, so the files do not give one. They need no ID either: Voxel writes an `id` line into `rig.yaml` the
first time the instrument opens. [Instrument files](instrument-files.md) explains each part of `rig.yaml`.

## Check it

Run a check after each edit:

```bash
uv run vxl check
```

The check reads `voxel.yaml` and every instrument without opening any device. It reports each problem with the place
in the file it refers to; `vxl check --json` adds its level and code:

```text
■ demo has 1 problem
  rig.optics.camera_x  'camera_x' is not a device or a part; declare it in 'parts'.
```

When the instrument opens, Voxel checks the devices it opened against the configuration, such as their capabilities
and pins. No software check can find a crossed cable or confirm that an optical part sits where the configuration
says it does.

`uv run vxl instrument` lists every instrument of the station with its problem count. `vxl instrument edit` changes
a file in your editor and checks it before it saves. The station
app lists a new instrument the next time it loads its instruments.
