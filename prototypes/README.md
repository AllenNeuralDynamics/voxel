# Prototypes

Try-out code, before it goes into `src/`. Plans, design notes and guidelines live in `notes/` (start at
`notes/index.md`).

Run each from the repo root.

| File | What |
| --- | --- |
| `seed_tasks.py` | Adds a few tasks to instruments of the station (`uv run -m prototypes.seed_tasks [name ...]`) |
| `seed_run.py` | Stores a made-up run of an instrument's plan in the records (`uv run -m prototypes.seed_run <name>`) |
| `planned_visits/` | 1 test rig per camera geometry (`rigs.py`), and the planner's coverage and map shadows checked on each (`check.py`; `PYTHONPATH=. uv run python -m prototypes.planned_visits.check`) |
| `orphans/` | Try-outs for `notes/plans/reliability.md`: what outlives a hard kill (`today.py`), 4 ways to notice it (`ways.py`), and the ZMQ disconnect (`zmq_watch.py`) |
| `calibration.py` | Power meter readings on each light path, in `calibration.json`; not used yet (`notes/plans/instrument.md` › Light) |
