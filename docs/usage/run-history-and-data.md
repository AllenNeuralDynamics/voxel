---
state: draft
---

# Run history and data

## Find the record and images

For a run written to the station's default local storage, find its run folder under `~/.voxel/store/`. The station
can use a different storage root, and its lab's metadata form can name run folders another way. Inside the run
folder, open `.voxel/acquisition.json`. The adjacent `acquisition.log.jsonl` holds the run log. Enable hidden files in
your file browser to see `.voxel`.

```text
<run folder>/
├── .voxel/
│   ├── acquisition.json
│   └── acquisition.log.jsonl
└── demo-region/
    └── 000000/
        └── gfp/
            └── gfp/
                └── camera.ome.zarr/
```

This is the first image with the default task folder rule. For any run, use the image's `locations` in
`acquisition.json` to find its dataset. A local location names a host and path. An object storage location names
a store, bucket, and key. The image transform maps array indices to specimen coordinates in micrometers.
If you start from an OME-Zarr dataset, its `zarr.json` identifies the acquisition, and the run's `.voxel` folder
is in an ancestor directory.
