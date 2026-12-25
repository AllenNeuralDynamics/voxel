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

### Drivers

- **TOPTICA iBeam smart laser:** Added serial power and emission control, with TTL gating on heads fitted with the pulse option.
- **Breaking:** Oxxius LBX lasers require `current_calibration` in place of `nominal_current_ma`.
  Use `vxl-calibrate-lbx` to generate the calibration for each laser.
- **Breaking:** Configure MPDS lines as modulators. `vxl-calibrate-mpds` takes a rig file in place of a sweep file.
  The `--example`, `--output` and `--fit` options are gone. The new command has not been tested on hardware.
- **Hamamatsu Camera:** Rewrote the driver with a new DCAM-API 4 binding, expanded readout and trigger controls,
  and dropped-frame reporting. Tested full-frame 8-, 12-, and 16-bit acquisition on an ORCA-Flash4.0 V3
  (C13440-20CU) over USB 3.
- **Newport Agilis AG-LS25:** Added open-loop stage positioning in µm with AG-UC2 and AG-UC8 controllers.
- **PI E-665 piezo:** Added closed-loop stage positioning over USB and RS-232 with the `pi-piezo` extra.

### Changed

- **Breaking:** The CLI and server moved to `vxl-app`. Replace `vxl[web]` with `vxl-app[station]` on stations.
- **Breaking:** Run `vxl setup` on each computer. Use `vxl start` in place of `vxl serve` or `vxl node <id>`.
  In `~/.voxel/voxel.yaml`, set `machine.store`, `machine.scratch` and `machine.max_ram_fraction` in place of the
  `VOXEL_STORE`, `VOXEL_SCRATCH` and `VOXEL_MAX_RAM_FRACTION` environment variables.
- **Breaking:** `vxl check` checks the computer's configuration and installed instruments. It no longer accepts paths.
- **Breaking:** Replace each instrument's `config.yaml` with `rig.yaml` and `default.yaml`.
  For SPIM rigs, [pick a template](docs/configuration/create-an-instrument.md#pick-a-template) and set `target: vxl_spim.Microscope`.
- **Breaking:** Profiles now map each channel name to its cameras and their lights instead of listing channel names.
- **Breaking:** Station uses a new `records.sqlite3` database. Acquisitions from 0.1.0 do not carry over.
- **Breaking:** rigup 0.2 devices declare facts, streams, queries and actions. Device `id` replaces `uid`.
- **Breaking:** In rigup, `unwrap()` now raises `RemoteError` for device failures. `TransportError` also inherits from `RemoteError`.
- `web/app` replaces `web/station` and includes the Hub routes. The shared viewers live in `web/viewer`.

### Removed

- **Breaking:** The Qt app (`vxl qt`) and the `qt` extra.
- **Breaking:** The `vxl-records` package and its presets.
- **Breaking:** Use `vxl devices` in place of the `vxl-drivers` shell.
- `vxl-drivers` no longer needs the `vortran-laser`, `obis-laser` or `pycobolt-laser` extras or the `aaopto-aotf` dependency.

### Fixed

- A missing AWS access key or secret key in a profile now gives a clear error.
- rigup: a device whose config `defaults` cannot be set is now closed, so it no longer keeps its port or its hub slot.
