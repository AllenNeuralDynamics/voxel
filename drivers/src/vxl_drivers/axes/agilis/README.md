# Newport Agilis linear stage: checks on the real stage

These notes cover `AgilisHub` and `AgilisLinearAxis` in this folder: an AG-LS25 or AG-LS25-27 linear stage on an
AG-UC8 or AG-UC2 piezo controller.

Written on 2026-12-06 from Newport's "Agilis Piezo Motor Driven Components User Manual" (A824E, sections 2, 4.6 and
5.7) and tested against a fake controller. On an AG-UC8 (firmware v2.2.1) driving AG-M100N mirror mounts, which have
no limit switch, the hub took remote mode, switched channels, read step counts, the step amplitude and the limit
switches, moved 1 axis +50 and -50 steps (60 ms each, about 660 steps/s) and gave the front panel back on dispose.
Homing was not run there: `MV` needs a limit switch.

These need a real AG-LS25 before a run depends on them:

1. Homing: `MV-3` stops at the lower switch, and `PH` reports that axis's switch closed there and open 100 steps
   above it.
2. A `PR` move that runs into a switch: does the controller stop, and does `TP` count only the steps it made?
3. `PH` gives 1 bit per axis of the selected channel (`PH1` axis 1, `PH2` axis 2): confirm with 2 stages on 1
   channel.
4. The measured step sizes: compare `step_size_um` after a measuring home with a dial gauge or a camera, and how much
   they change along the travel, with load, and from run to run.
5. The travel between the 2 switches: the driver takes Newport's 12 mm (AG-LS25) and 27 mm (AG-LS25-27).
6. The time a measuring home takes at the set amplitude (`MV4` and `MV-4` across the whole travel at 666 steps/s).

To open a stage in Python:

```python
from vxl_drivers.axes.agilis import AgilisHub, AgilisLinearAxis

hub = AgilisHub("COM16")
x = AgilisLinearAxis("x", hub=hub, channel=1, axis=1, model="AG-LS25")
x.home(wait=True, timeout_s=600)  # measures the step size the first time
x.move_to(2_000.0)  # µm above the lower switch
```
