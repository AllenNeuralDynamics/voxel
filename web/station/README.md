# @voxel/station

The station app: the browser window onto 1 station. It shows what the station's feed sends, and it sends each change
as an HTTP operation.

From the repository root:

```bash
vp -C web install
vp -C web/station dev
vp -C web/station run check
vp -C web/station build
```

The build goes to `src/vxl/web/static/`, and `vxl start` serves it. In development, Vite passes `/api` to the
station's server on port 8000.
