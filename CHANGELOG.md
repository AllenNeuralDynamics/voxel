<!--
How to write this changelog

- Write for the people who use Voxel: operators, rig maintainers, and developers who build on its packages. Say what
  changed for them, not how the code changed.
- Add an entry only for a change someone would notice: a new feature; changed behavior, config or a command;
  something removed; a fixed bug that users could hit; a security fix.
- Leave out refactors and renames inside the code, tests, CI, formatting, notes-only changes, and dependency updates
  that do not change what users install.
- 1 entry for each feature, even when it took many commits: update the entry, do not add another.
- 1 line for each entry. Add a second line only when the user must do something, such as change a config file.
- Group entries under Added, Drivers, Changed, Deprecated, Removed, Fixed and Security. Start a breaking change with
  **Breaking:**.
- Name the package when it is not vxl, for example "vxl-drivers: ...".
- Write the entry in the same commit or pull request as the change, under Unreleased.
- At release: rename Unreleased to "[x.y.z] - YYYY-MM-DD", start a new empty Unreleased above it, bump the versions,
  and tag after the release is validated on main.

The format follows https://keepachangelog.com/en/1.1.0/, and the versions follow https://semver.org/.
-->

# Changelog

## [Unreleased]

### Added

- Package API references for the six Python packages and `@voxel/kit` are available in the docs development preview.

- A new station app in the browser: instruments, devices, profiles, light paths, timing, stage, run planning, live
  view and acquisition history.
- vxl-spim: the SPIM instrument kind, with tiled acquisition planning (zones, overlap, alternating scans) and
  starter templates such as `vxl_spim/z-step`. Set `target: vxl_spim.Microscope` in existing SPIM rig files.
- `vxl station check` checks `station.yaml` and every instrument folder, and reports each problem as fatal, error or
  warning.
- `vxl devices shell` opens the devices of a rig file to try them without an instrument.
- `vxl --version`, shell completion for commands, instrument names and template names, and help with an example
  for each command.
- `vxl-server`, the web server of 1 station, which `vxl station start` runs.
- Light devices: modulators and shutters next to lasers, each with its power set in software or by a digital or
  analog signal.
- Signal outputs: on-demand outputs and clocked waveform generators on NI cards, and a simulated card.
- A simulated camera that images seeded beads at the stage position, so a run can be tried without hardware.
- Each run records its acquisition, its log and each visit's image positions, next to the images and in the
  station's records.
- `VOXEL_HOME` moves the whole Voxel folder; a machine-wide RAM budget is shared by the processes on 1 computer.
- ome-zarr-writer: a writer can drop whole batches when every slot is busy, and reports the dropped frames.

### Drivers

- **TOPTICA iBeam smart laser:** Added serial power and emission control, with TTL gating on heads fitted with the pulse option.
- **Hamamatsu Camera:** Rewrote the driver with a new DCAM-API 4 binding, expanded readout and trigger controls,
  and dropped-frame reporting. Tested full-frame 8-, 12-, and 16-bit acquisition on an ORCA-Flash4.0 V3
  (C13440-20CU) over USB 3.
- **Newport Agilis AG-LS25:** Added open-loop stage positioning in µm with AG-UC2 and AG-UC8 controllers.
- **PI E-665 piezo:** Added closed-loop stage positioning over USB and RS-232 with the `pi-piezo` extra.

### Changed

- **Breaking:** an instrument is a folder `<name>.voxel` with `rig.yaml`, `default.yaml` and `state.json`, in place
  of `config.yaml` and `state.json`.
  Write each rig's `rig.yaml` and `default.yaml` again, starting from a template in
  `instruments/spim/src/vxl_spim/templates/`.
- **Breaking:** each command takes a subcommand: `vxl serve` is `vxl station start`, `vxl check` is
  `vxl station check`, and `vxl node <id>` is `vxl node start <id>`.
- **Breaking:** profiles name their channels by color, then camera, then light.
- **Breaking:** rigup 0.2: devices declare facts, streams, queries and actions, and a device id replaces its uid.
- vxl-drivers: the lasers, the MPDS (now a modulator), and the ASI Tiger and Micronix MMC-100 axes use the new device
  API.
- The station keeps its records in a new `records.sqlite3`; acquisitions from 0.1.0 are not carried over.

### Removed

- **Breaking:** the Qt app (`vxl qt`) and the `qt` extra.
- **Breaking:** the old web app, and the `vxl-records` package with its presets.
- vxl-drivers: the `vortran-laser`, `obis-laser` and `pycobolt-laser` extras and the `aaopto-aotf` dependency; the
  drivers now talk to the hardware themselves.

### Fixed

- A missing AWS access key or secret key in a profile now gives a clear error.
