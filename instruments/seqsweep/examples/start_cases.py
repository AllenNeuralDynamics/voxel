"""Start cases: open the simulated rig in each of the four states it can be switched on in, and show the log.

No hardware and no server: run it from ``instruments/seqsweep`` with ``uv run python examples/start_cases.py``.

Each case logs ``Start case: ...`` before anything moves, then one ``After ...`` line per step, so the order of the
steps and where Z and XY are after each one can be read from the output. The four cases:

1. Z referenced, XY at home:        park Z, home XY
2. Z referenced, XY away from home: park Z, home XY
3. Z not referenced, XY at home:    reference Z, park Z
4. Z not referenced, XY away:       retract Z, home XY, reference Z, park Z
"""

import asyncio
import logging
import sys
from pathlib import Path

import yaml
from seqsweep.devices.scan_controller.simulated import SimulatedScanController
from seqsweep.seqsweep import SeqSweep
from seqsweep.seqsweep_config_model import SeqSweepSystemConfig

CONFIG = Path(__file__).parents[1] / "configs" / "defaults" / "seqsweep_simulated" / "default.yml"
XY_AWAY_MM = (50.0, 20.0)  # where the simulated XY stage starts in the "away" cases; home is (0, 0)

# (title, Z referenced, XY away from home)
CASES = [
    ("1. Z referenced, XY at home", True, False),
    ("2. Z referenced, XY away from home", True, True),
    ("3. Z not referenced, XY at home", False, False),
    ("4. Z not referenced, XY away from home", False, True),
]


def build(z_referenced: bool) -> SeqSweep:
    """A SeqSweep on the shipped simulated config, with Z switched on referenced or not."""
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    data["rig"]["devices"]["z"]["init"]["referenced"] = z_referenced
    return SeqSweep(SeqSweepSystemConfig(**data, logging={"version": 1}))


def run_case(title: str, z_referenced: bool, xy_away: bool) -> None:
    print(f"\n=== {title} ===", file=sys.stderr)  # the same stream as the log, so the order is kept
    original_init = SimulatedScanController.__init__

    def start_away(self: SimulatedScanController, *args: object, **kwargs: object) -> None:
        original_init(self, *args, **kwargs)  # type: ignore[arg-type]
        self._x_mm, self._y_mm = XY_AWAY_MM  # the simulated stage has no setting for this: it is set after the build

    if xy_away:
        SimulatedScanController.__init__ = start_away  # type: ignore[method-assign]
    try:

        async def open_and_close() -> None:
            seqsweep = build(z_referenced)
            await seqsweep.open()
            await seqsweep.close()

        asyncio.run(open_and_close())
    finally:
        SimulatedScanController.__init__ = original_init  # type: ignore[method-assign]


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="  %(levelname)-7s %(message)s")
    logging.getLogger("seqsweep").setLevel(logging.INFO)  # the open's own log lines; the rig's chatter stays quiet
    for case in CASES:
        run_case(*case)


if __name__ == "__main__":
    main()
