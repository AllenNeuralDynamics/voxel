# ASI Tiger linear axis: checks on the real stage

These notes cover `TigerLinearAxis` in [`asi.py`](asi.py).

Written on 2026-11-20 from ASI's docs (docs.asiimaging.com) and tested against a fake controller. These need the real
stage before a run depends on them:

1. A sweep's pulses: is there one exactly at the stop, how many come for a span, and do they leave on the card's TTL
   output with no `TTL Y` setting?
2. After a sweep, does the stage go back to the start by itself (the retrace)?
3. The run-up (`run_up`): the driver estimates speed x (ramp / 2 + 50 ms) x 1.5 + 20 µm. Measure the real one.
4. Steps: 1 relative move on the ring buffer in TTL-triggered mode steps on every pulse. Check that it stops once the
   driver disarms it at the last step, and how close a pulse may come before the disarm.
5. `halt` stops the whole card (ASI has no per-axis halt): confirm which axes share a card on each rig.
6. The lowest speed an axis holds steady (`SPEED_RANGE_UM_S` guesses 1 µm/s).

To watch a Tiger stage's position live: `uv run python -m vxl_drivers.axes.tiger_stage --port COM3`.
