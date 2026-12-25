---
state: draft
---

# vxl-app

`vxl-app` provides the `vxl` command, the Station service, the Hub and the web server. Its Python modules
live under `vxl_app`. The Station uses the [vxl](../vxl/index.md) library to run instruments.

| Install option | What it runs |
| --- | --- |
| `vxl-app[station]` | A Station with a local or remote Hub, instrument drivers and SPIM support |
| `vxl-app[hub]` | A standalone Hub for remote Stations, without the instrument library |
| `vxl-app[nodes]` | Device nodes for a Station on another computer |

The base package provides `vxl setup` and `vxl check`. The workspace's development dependencies include
`vxl-app[station]` so you can run `uv run vxl start` from the repository root.

[Install a station](../../configuration/install-a-station.md) covers setup.
[Architecture](../../development/architecture.md) explains how the services work together.
