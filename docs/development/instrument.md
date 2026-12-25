---
state: draft
---
# Instrument core

This page tells how the instrument core works, for developers who change it.

## Purpose

An instrument is a folder of files, the devices those files name, and a scheduler that lets 1 command at a time use
them. `vxl.instrument` holds what every instrument kind shares: reading the folder, opening and checking the devices,
the saved state and its undo history, profiles and how they are applied, the read side that screens subscribe to, and
the problems that refuse an open or a Start. A kind, such as SPIM's `Microscope`, subclasses `Instrument` and adds its
own config fields, state fields, view fields, operations and long-running work such as preview and acquisition.

The station hosts 1 open instrument at a time. The instrument knows nothing of HTTP or the feed. The web layer turns
its declared operations into routes and its view into feed topics (see [architecture](architecture.md)).

## Parts

| Part | Where |
| --- | --- |
| `Instrument`, `InstrumentView`, joined edits (`StateEdit`) | `src/vxl/instrument/base.py` |
| `BasicInstrument`: a kind with nothing of its own, used by the core tests | `src/vxl/instrument/basic.py` |
| `InstrumentConfig` (`rig.yaml`), `Stage`, the `NotDefault` mark | `src/vxl/instrument/config.py` |
| `InstrumentState`, `Profile`, `Task`, the position rules, the update field sets | `src/vxl/instrument/state.py` |
| `InstrumentFolder`: reading and creating a folder without hardware | `src/vxl/instrument/folder.py` |
| `InstrumentStore`: the saved state, `state.json`, `default.yaml` and its backups | `src/vxl/instrument/store.py` |
| `HAL` and `DeviceView`: the open devices, by name and by role | `src/vxl/instrument/hal.py` |
| `check_operations`, `InstrumentInterface` | `src/vxl/instrument/interface.py` |
| The live image relay and its planes (`LiveRelay`, `LiveView`) | `src/vxl/instrument/live.py` |
| Operation declarations and the checks on them | `rigup/src/rigup/interface/operations.py` |
| `ActivityScheduler`, `Activity`, `ActivityInfo` | `rigup/src/rigup/activity.py` |
| `UndoHistory` | `vxlib/src/vxlib/history.py` |
| `Level`, `Problem`, `Problems`, `Alert`, `RejectedError`, `NotFoundError`, `StaleError` | `vxlib/src/vxlib/issues.py` |
| `StartupError` | `src/vxl/errors.py` |
| The SPIM kind: `Microscope`, `SPIMView`, `AcquisitionInfo` | `instruments/spim/src/vxl_spim/instrument.py` |
| `SPIMConfig`, `SPIMState`, `Planner` | `instruments/spim/src/vxl_spim/` (`config.py`, `state.py`, `plan.py`) |
| Starter templates for SPIM | `instruments/spim/src/vxl_spim/templates/` |

Optics, wiring and timelines are in `src/vxl/optics.py`, `src/vxl/wiring.py` and
`src/vxl/instrument/signals.py`.

## How it works

### The folder

Each instrument lives in `~/.voxel/instruments/<name>.voxel/`:

```text
<name>.voxel/
├── rig.yaml       hardware: devices, parts, stage, wiring, optics; `target` names the kind's class
├── default.yaml   the default state
├── state.json     the current state; missing means start from the defaults
└── backups/       earlier copies of default.yaml
```

`InstrumentFolder.read` reads all 3 files with no hardware and never raises. It imports the class that `target` names,
validates `rig.yaml` against that class's `config_cls` and the 2 state files against its `state_cls`, and returns
each file's raw content and model together with every problem at its place. A file is checked only when the files it
depends on passed. The station uses this to list installed instruments and show their problems before any is opened.
`InstrumentFolder.create` makes a new folder from a template, which has a `rig` (without an id or name) and a
`default`; the id is generated once and never changes.

### Config and state

`InstrumentConfig` is `rig.yaml`: who the instrument is, what is on its bench, the stage axes and their specimen
ranges, the wiring, the optical graph, and `autosave`, which names the device properties whose changes are saved into
the active profile. It never changes while the instrument is open. `InstrumentState` is what the operator edits:
the profiles, the positions the instrument sets for every profile, the plan of tasks, and `metadata_cls`, the form of
each task's metadata.

A kind names its classes in its class line, such as `Microscope(Instrument[SPIMConfig, SPIMState, SPIMView])`, and
`__init_subclass__` stores them as `config_cls`, `state_cls` and `view_cls`. The kind's state subclass adds fields
(SPIM adds task defaults and writer settings) and extends `problems()`. A state field marked `NotDefault`, such as
`plan`, describes the specimen rather than the instrument and is never saved as a default.

### Opening and closing

The constructor builds the store, the HAL and the scheduler without touching hardware. It raises `StartupError` when
the folder has a fatal problem, and `TypeError` when the folder names a different class.

`open()` runs as 1 operation:

1. The HAL opens the rig through `rigup`, asks each device what it is, wraps it in the handle class of its kind, and
   checks it against the role `rig.yaml` gives it: stage axes are linear axes, detectors are cameras, light sources
   are lasers, light routers are discrete axes. It also checks the `autosave` names, reads each camera's sensor and
   each stage axis's limits, and checks the wiring against the pins devices report. Any error closes the devices
   again and raises `StartupError`. On success it publishes a `DeviceView` per device and turns every laser off.
2. The instrument finds the object stores that every camera's computer can reach with the same connection.
3. The kind's `_open_problems()` run; SPIM refuses a channel camera that is a line camera.
4. Each stage axis is read once, the live relay starts, and the active profile is applied.

`close()` ends every activity, stops the live relay, clears the undo history, turns the lasers off and closes the
devices. `stop()` is a failsafe that never waits for the running command: it ends every activity and runs every
failsafe of every device.

The HAL is the only code that holds raw device handles. It exposes them by name (`device()`) and by role (`stage`,
`area_cameras`, `line_cameras`, `routers`, `signal_generators`), and keeps lasers, modulators and shutters private:
callers ask it to set powers and control modes, light the specimen, or make it dark.

### Commands and the scheduler

Every command that uses devices or the saved state runs inside `self._scheduler.run(name, requires=...)`. The
scheduler runs 1 operation at a time; an operation started inside another joins it without waiting. `requires` lists
resources: device ids, the store, the active-profile cell, the power-mode cell. A device that others depend on, such
as a hub, covers them, so requiring the hub also requires its axes.

An activity is long-running work, such as a preview or an acquisition, started with `scheduler.start(info, requires,
stop=..., restart=...)`. When an operation requires a resource an activity holds, the scheduler restarts the activity
around the operation, or refuses the operation with `ActivityBusyError` when the activity has no restart. The preview
can restart, so changing a device it uses relights the sample; an acquisition cannot. `view.activities` carries each
activity's `ActivityInfo`, which a kind subclasses for progress (`AcquisitionInfo` has the visit index, the visit
count and `stopping`).

Device commands follow 1 rule: a device's queries and failsafes run at once and skip the scheduler, and its actions
wait for the running command and are refused while an activity that cannot restart holds the device. Property writes
go through `set_device_properties`, which holds only the store.

An acquisition holds every device, the store, the active profile and the power mode, with no restart, so every edit
and every device action is refused while it runs. Its loop runs in its own task and never calls `scheduler.run`: the
scheduler would refuse it, and `close()` holds the scheduler while `stop_all()` waits for the loop's cleanup, so taking
the lock there would deadlock. The task is created with a fresh `contextvars.Context` so it does not inherit the
"inside an operation" mark of `start_acquisition`, which would let its calls skip the lock. The loop calls
`_apply_profile`, `_move_axis` and the device handles directly, and ends its activity itself. `stop_acquisition` is a
failsafe that also skips the scheduler. The rest of the run is in `instruments/spim/src/vxl_spim/instrument.py`.

### Declared operations

A method becomes part of the instrument's interface when it carries 1 of the declarations from `rigup.interface`. The
declaration says what the method does to the instrument, not how a client reaches it.

| Declaration | Declares |
| --- | --- |
| `@create("plan")` | adds 1 item to a collection in the state; `key=` for a map, where the caller picks the key |
| `@update("plan", key="task_id")` | changes some fields of 1 item; without `key`, of a single model such as `writer` |
| `@delete("plan", key="task_id")` | removes 1 item |
| `@query(on=..., verb=...)` | reads with arguments and changes nothing |
| `@action(on=..., verb=...)` | any other change |
| `@failsafe(on=..., verb=...)` | makes the instrument safe and takes no required arguments |

Devices use the same `@query`, `@action` and `@failsafe`. Plain reads need no declaration, since every read is served
from the view. `Instrument.execute(name, args)` runs an operation by name after checking the arguments against the
declaration, and `interface` describes every operation with the JSON Schema of the view.

The checks run when the class is defined, so a bad declaration fails on import. `rigup` checks each method alone:
`self` first, named arguments only, `**fields` only as `Unpack[SomeTypedDict]`, a key with no default, an update whose
fields are all optional, and an override that keeps the base's declaration and arguments. `check_operations` then
checks `create`, `update` and `delete` against the kind's state model: the resource is a path in the state, a keyed
operation targets a list whose items have a `Key` field or a map, the key argument has the collection's key type, and
an update names only fields of the item with the item's types. Keys are identifiers (ASCII letters, digits, `_` and
`-`), so they never contain a path separator.

The base declares the operations every kind has in the same form: undo and redo, selecting and applying profiles,
saving device values to a profile, timelines and tuning knobs, powers, stage moves, the metadata form, and default
state. A resource whose fields differ by kind is declared by the kind: each kind declares its own `update_profile`,
`add_task` and `update_task` with its own field set, and calls a base helper (`_update_profile`, `_add_task`,
`_update_task`) that records the change as 1 edit. A kind cannot widen a base's `Unpack` fields in an override,
because a `TypedDict` is open and the type checker refuses it. A kind that extends a base command overrides it,
repeats the declaration, and calls `super()` inside its own command with the same `requires`.

### Station HTTP API

Send requests through the Voxel server. Under `/api/stations/{station_id}`, list installed instruments with
`GET /instruments` and inspect one with `GET /instruments/{name}`. Open it with `POST /sessions` and a body
such as `{"instrument": "demo"}`. Use the returned session ID for every request to that open instrument.
`DELETE /sessions/{session_id}` closes it. A closed ID returns 404 even after the same instrument reopens.

Under `/sessions/{session_id}/instrument`, GET the root for the current view (including state) or
`/interface` for operation declarations. Use the declared Python name for each operation.

| Request | Purpose |
| --- | --- |
| `GET /queries/stage_position` | Run a query. Pass named arguments in the optional URL-encoded JSON object `args`. |
| `POST /commands/start_preview` | Run a command. Send named arguments as a JSON object. |
| `GET /devices/{device_id}` | Read a device view. |
| `PATCH /devices/{device_id}` | Set properties from a JSON object. |

Devices use the same `/queries/{name}` and `/commands/{name}` paths under `/devices/{device_id}`.
The server supplies operator arguments from the request. Commands with no result return 204.

### The store and the default state

`InstrumentStore` holds the saved state, and only the instrument holds the store. `update()` takes a value per key
path, where `ABSENT` removes a key and `Merge` adds keys to a dict. Every change is validated as a whole state, checked
against `rig.yaml`, written atomically to `state.json`, and only then sent to subscribers. An unchanged state is
dropped without a save. An edit is refused only for an error it adds: an error the state already had, such as a task
gone stale after a rig change, never blocks other edits or its own fix.

`default.yaml` is a second state, read by `restore_default_state` and written by `save_as_default_state`, each over
chosen key paths or over every field that can be a default. Before the file changes it is copied into `backups/`, which
keeps the newest 5 copies.

### Edits and undo

A command that changes the state opens `_state_edit(label)`, an operation that requires the store, and records its
values through the edit. Each record is saved at once, so later steps of the command read the new state; the edit keeps
each path's value before its first record and after its last. An edit opened inside another joins it, through a
context variable, so the outermost edit makes 1 history entry and a failure anywhere puts every path back. 1 request is
therefore 1 undo step. Updates may pass an `edit_id`, and consecutive edits with the same id merge into 1 entry, as
when a slider is dragged.

`UndoHistory` lives in memory, keeps the last 50 entries, and is cleared when the instrument closes. Undo and redo
change only the saved state; no device moves until `apply_profile` runs. Some writes save straight to the store and add
no history entry: values saved by `autosave` after a device property write, powers, generator timelines and tuning
knobs.

### Profiles

A profile is what is on at the same moment: its channels (each camera and the light it uses), device positions,
light powers (full and dim), device properties, setup commands, a timeline per signal generator, and the tuning knobs
shown for it. A kind adds fields; SPIM adds each camera's sensor region and the frame spacing along the scan axis.

1 profile is active, the first until another is selected, and the power mode says whether its full or dim powers are
in use.

`_apply_profile` sets the devices in a fixed order: every light dark; positions, first the instrument's own (worked out
from the stage position for devices that follow the stage) and then the profile's; properties; setup commands; each
generator's cycle on its own clock; the control mode and power of each laser and modulator. Only when every step
succeeds does the profile become active, and every live stream is restarted, since older frames no longer match the
devices. A power outside a device's range is refused before any device changes. Saved settings that a device cannot
take (a property it lacks or cannot write, a command it lacks, a slot it does not have) are errors that refuse a Start,
and apply skips them. SPIM's override then sets each camera's region.

`select_profile` and `apply_profile` require the active profile, every device the profile uses, the devices the
instrument positions, and every laser, so a running preview restarts around them.

### The view

`Instrument.view` is the single read side. It is a `Computed` over the sources that `_view_sources()` returns, 1 per
field of the view class, plus the config, which never changes. The base view has the config, the state and the default
state, the undo and redo labels, the active profile and power mode, the running activities, the device views, the
reachable object stores, the live image, the metadata form's JSON Schema, the name of the running operation, the
alerts, and the tuning knobs of the active profile.

A kind adds a field by subclassing `InstrumentView`, naming that class as the third type parameter, and adding 1
source in its `_view_sources()`. `SPIMView` adds the preview channels, the plan of each task and the footprints it
names, the plan fingerprint that Start compares against, and the tile a new task would cover. The view is a
`TopicModel` (`vxlib.schema`): each field, each key of a mapping field, and each item of a list of TopicModels is its
own feed topic, so a change to 1 task's plan sends only that task. The keys must be identifiers. Each subclass says
`frozen=True` on its class line.

### Problems and alerts

Every check returns `Problems`, each with a code, a message, a key path to the value at fault, and a `Level`:

| Level | Refuses | Examples |
| --- | --- | --- |
| `fatal` | building or opening the instrument | an invalid file or rig; a bad profile; a device that fails at open |
| `error` | Start | a task with a missing profile, an empty required field, or no plan |
| `warning` | nothing | a device property or position that differs from the active profile |

Levels are ordered, and saved and sent by their lowercase name. `as_fatal()` raises errors to fatal where a check's
result must block the open.

While the instrument is open, `_live_issues()` works out what is wrong now, and the view carries the result as
`Alert`s, each with the time it began. Alerts are not recomputed while an operation runs, since devices differ from the
profile for a moment while it is applied. A kind adds its own issues and the sources they read (`_issue_triggers`);
SPIM adds tasks without a plan or a stop and runs past the stage limits. A Start works the errors out again with
`_start_errors()` instead of trusting the view.

## Rules

- `rig.yaml` does not change while the instrument is open.
- Only the instrument holds the store, and only the HAL holds device handles. Screens and the web layer read the view
  and call declared operations.
- Every command that uses a device or the saved state runs through the scheduler and names what it requires. Device
  queries and failsafes, `stop` and `stop_acquisition` are the only paths that skip it.
- Code inside an activity's own task never calls `scheduler.run`, and such a task starts with a fresh
  `contextvars.Context`.
- A state change is saved to `state.json` before subscribers hear of it, and is refused when it adds an error.
- Undo and redo change only the saved state; devices change when a profile is applied.
- 1 declared operation call is at most 1 undo step.
- An override of a declared operation repeats the declaration and keeps its arguments and what it does.
- A method that refuses its input raises `RejectedError` (or `NotFoundError`); a built-in error means a bug.
- `fatal` problems block the open, `error` problems block Start, and Start checks them again itself.
- The base holds what every kind has in the same shape (tasks, metadata, profiles, undo, the records handle). Work
  that drives devices over time, such as preview and acquisition, belongs to the kind.
- Device names starting with `__`, and the name `specimen`, are reserved.
- A metadata update merges into the stored group. Fields that the update does not name keep their values.
