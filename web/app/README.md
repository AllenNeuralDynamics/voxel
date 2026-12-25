# @voxel/app

Voxel's SvelteKit app for the Hub, Station and Live windows.

Run these commands from the repository root.

```bash
uv sync
vp -C web install
vp -C web/app run dev
vp -C web/app run check
vp -C web/app run test
vp -C web/app run build
```

For development, run `uv run vxl start` in a separate terminal.
`vxl start` serves the built app from `app/src/vxl_app/server/static/`.
