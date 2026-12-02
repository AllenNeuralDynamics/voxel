# Benchmarks

Run these modules from the repository root. Each invocation appends records to
`bench/results/<benchmark>/<host>.jsonl`. Each row includes its settings, measurements, timestamp, machine,
package versions, and Git revision and dirty flag when available. A sweep shares one `run_id` across its points.

## Run a benchmark

| Module | What it measures |
| --- | --- |
| `bench.write.run` | Writes blocks of real exaSPIM frames at a requested capture rate. Compares writer backends and local, direct S3, or staged S3 storage. |
| `bench.write.sweep` | Runs the grid in `bench/write/sweep.py`, loading input blocks once and reusing writers by backend and slot count. Appends to the same write results. |
| `bench.downsample.run` | Times pyramid generation for each reduction and thread count. Keeps the individual repeat times and their median. |
| `bench.storage.transfer_speed` | Measures bytes moved and elapsed time for an s5cmd upload at each worker count. |

```bash
uv run -m bench.write.run --fps 16 --backends ts,zarrs --modes local --slots 4 --batches 20
uv run -m bench.write.sweep --batches 20 --samples 1
uv run -m bench.downsample.run --threads=1,2,4,8 --reductions=gaussian,mean
uv run -m bench.storage.transfer_speed --total-gb 16 --numworkers 64,128,256
```

The write benchmark reads sample blocks anonymously from public S3. Set `VOXEL_BENCH_S3_ENDPOINT`,
`VOXEL_BENCH_S3_REGION`, `VOXEL_BENCH_S3_BUCKET`, and `VOXEL_BENCH_S3_PREFIX` to select the benchmark's own
object store. The write runner records `VOXEL_NUMBA_THREADS`, `VOXEL_TS_CONCURRENCY`, and
`VOXEL_ZARRS_SHARD_WORKERS` for comparisons across invocations.

Both write runners clear their local output and scratch directories and attempt to clear the configured
`_writebench/` S3 prefix **before** running, even for a local-only run. A single run with `--keep` skips final
cleanup. A sweep with `--keep` still purges individual point targets, including the last one. The JSONL
measurements live outside these temporary targets.

## Read the results

Generate the HTML report from existing local write records. With the member's analysis dependencies installed:

```bash
uv run --project bench --group analysis -m bench.write.report --open
```

The report writes `bench/results/write/report.html` and loads Plotly from a CDN when viewed. It compares runs,
then shows each recorded point's settings, stage durations, and batch timeline. To include other machines,
run `uv run -m bench.sync pull` first. Pull skips this host's own files. Use `uv run -m bench.sync push` to
replace each of this host's remote JSONL files with its local copy.

The write report accepts both `run.batch_frames` and its earlier name, `run.batch_z`, in the same history.

For analysis in Python, `bench.write.loaders.load()` returns one row per recorded point.
`batch_timeline()` returns one row per batch. Join on `record_id` to keep points in the same sweep distinct.

| Write metric | Interpretation |
| --- | --- |
| `eff_fps` | Frames divided by collection time, including deliberate pacing and stalls. |
| `mb_s` | Stored decimal megabytes divided by wall time through image close. |
| `ratio` | Raw bytes divided by stored bytes. |
| `drain_s` | Time from the last collection end to the last flush end. Transfer is timed separately. |

To add a benchmark, define its settings and result models and pass them to `bench.harness.Results.append()`.
The shared harness adds provenance. Keep metric definitions with the corresponding loader.
