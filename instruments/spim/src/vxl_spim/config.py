"""The files of a SPIM instrument: ``rig.yaml``, ``default.yaml`` and ``state.json``."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Self

from pydantic import Field, PositiveFloat, model_validator
from vxl_core.devices.base import DeviceId
from vxl_core.devices.camera import AreaROI
from vxl_core.devices.signals.generator.base import InputEdges, OwnClock
from vxl_core.instrument.codes import FileIssueCode
from vxl_core.instrument.config import InstrumentConfig, Stage
from vxl_core.instrument.state import Profile
from vxl_core.optics import SpecimenAxis
from vxl_core.wiring import DigitalWire, Wire
from vxlib.issues import Problem, Problems
from vxlib.schema import FrozenModel
from vxlib.units import Portion

from .codes import SPIMIssueCode

SOFTWARE = "software"
"""The pacer of a capture that the program runs frame by frame."""

type Motion = Literal["step", "sweep"]
"""``step``: move, stop, take the frame. ``sweep``: take frames while moving."""


SWEEP_MARGIN = "5 %"
"""The margin of a sweep that gives none: a generator ignores a pulse while it plays a cycle, so pulses need slack."""


class Scan(FrozenModel):
    """Select the scan axis, stage motion and frame timing for a SPIM capture.

    A step scan can use device pulses or ``pacer: software``, which moves the stage
    frame by frame. A sweep needs a hardware pacer. Its ``margin`` reduces the speed
    below frame spacing divided by frame time, leaving time for each cycle to finish.
    A sweep with no explicit margin uses ``SWEEP_MARGIN``.
    """

    axis: SpecimenAxis
    motion: Motion
    pacer: DeviceId | Literal["software"] = Field(
        description="Timing device ID. Use `software` to pace a step scan one frame at a time."
    )
    margin: Portion | None = Field(
        default=None,
        description=f"Omit for a step scan. A sweep uses {SWEEP_MARGIN} when the margin is omitted or null.",
    )

    @model_validator(mode="before")
    @classmethod
    def _default_margin(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("motion") == "sweep" and data.get("margin") is None:
            return {**data, "margin": SWEEP_MARGIN}
        return data

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.motion == "step" and self.margin is not None:
            raise ValueError("'margin' is for a sweep; a step has none")
        if self.motion == "sweep" and self.pacer == SOFTWARE:
            raise ValueError("The program can pace a step, not a sweep")
        return self

    @property
    def spaced_by(self) -> Literal["move", "steps", "pulses"]:
        """What spaces the frames: a sweep's pulses, steps on a pacer's pulses, or the moves of a scan that the program
        runs."""
        if self.motion == "sweep":
            return "pulses"
        return "move" if self.pacer == SOFTWARE else "steps"

    def tiled(self) -> list[SpecimenAxis]:
        """The stage axes that a capture does not move."""
        return [axis for axis in Stage.axes() if axis != self.axis]


@dataclass(frozen=True)
class TriggerChain:
    """Trigger sources for one profile and scan. Starters run without an incoming pulse.
    Each entry in ``waits`` identifies the wire that triggers that device. Required
    devices unreachable from any starter appear in ``unstarted``.
    """

    starters: tuple[DeviceId, ...]
    waits: Mapping[DeviceId, Wire]
    unstarted: tuple[DeviceId, ...]

    def start_of(self, generator: DeviceId, count: int) -> OwnClock | InputEdges:
        """How ``generator`` starts each cycle of a scan of ``count`` frames: on the pulses of the wire that triggers
        it, whose sender counts them, or ``count`` cycles on its own clock when nothing does."""
        wire = self.waits.get(generator)
        return OwnClock(count=count) if wire is None else InputEdges(pin=wire.inputs_on(generator)[0])


class SPIMConfig(InstrumentConfig, frozen=True):
    """The rig of a SPIM instrument: `rig.yaml` in the instrument's folder, written by hand or from a template.
    `scan` selects the axis that a capture moves and the device that paces it.
    """

    scan: Scan = Field(description="SPIM only. Select the stage axis and how the capture is paced.")

    def problems(self) -> Problems:
        problems = super().problems()
        problems += self._software_problems()
        problems += self._scan_problems().under("scan")
        return problems

    def _software_problems(self) -> Problems:
        problems = Problems()
        if SOFTWARE in self.all_devices or SOFTWARE in self.parts:
            msg = "'software' names the program as the pacer of a scan, so no device takes it."
            problems.add(FileIssueCode.RIG_RESERVED_NAME, msg, *self.component_location(SOFTWARE))
        return problems

    def _scan_problems(self) -> Problems:
        problems = Problems()
        pacer = self.scan.pacer
        if pacer != SOFTWARE and pacer not in self.all_devices:
            problems.append(
                Problem.not_configured("Device", pacer, code=SPIMIssueCode.RIG_SCAN_PACER_MISSING, loc=("pacer",))
            )
        return problems


class SPIMProfile(Profile):
    """Set frame spacing in specimen µm along the scan axis. Each ``fov`` entry
    selects a camera's readout region in unbinned sensor pixels. A camera omitted
    from ``fov`` uses its full sensor.
    """

    spacing: PositiveFloat
    fov: dict[DeviceId, AreaROI] = Field(default_factory=dict)

    def problems(self, config: InstrumentConfig) -> Problems:
        if not isinstance(config, SPIMConfig):
            raise TypeError(f"a SPIMProfile is for a SPIMConfig, not a {type(config).__name__}")
        problems = super().problems(config)
        for camera in self.fov.keys() - self.lights().keys():
            msg = f"'{camera}' has a region in 'fov' but is not a channel of the profile."
            problems.add(SPIMIssueCode.PROFILE_FOV_NOT_CHANNEL, msg, "fov", camera)
        if not self._channel_problems(config):  # a wrong channel would repeat as the problems of the chain
            problems += self._chain_problems(config)
        return problems

    def trigger_chain(self, config: SPIMConfig) -> TriggerChain:
        """Trace the profile's digital connections from the pacer. The first wire to reach a waiting
        camera, generator or stepping axis supplies its trigger. A sweeping axis never
        waits for a step pulse. With software pacing, the program moves the axis and
        starts each generator directly.
        """
        by_program = config.scan.pacer == SOFTWARE
        waiting = {*self.lights(), *self.timelines}
        if config.scan.motion == "step" and not by_program:
            waiting.add(config.stage.device(config.scan.axis))
        starters = tuple(sorted(self.timelines)) if by_program else (config.scan.pacer,)
        pulses = [(pin, wire) for pin, wire in self.live_inputs(config).items() if isinstance(wire.config, DigitalWire)]

        waits: dict[DeviceId, Wire] = {}
        reached, pending = set(starters), list(starters)
        while pending:
            sender = pending.pop(0)
            for pin, wire in pulses:
                if wire.sender == sender and pin.device in waiting and pin.device not in reached:
                    waits[pin.device] = wire
                    reached.add(pin.device)
                    pending.append(pin.device)
        return TriggerChain(starters=starters, waits=waits, unstarted=tuple(sorted(waiting - reached)))

    def _chain_problems(self, config: SPIMConfig) -> Problems:
        """Each device of this profile that nothing starts. When wires reach it and none carries a signal, the
        problem is the signal that this profile does not play."""
        problems = Problems()
        if config.scan.pacer != SOFTWARE and config.scan.pacer not in config.all_devices:
            return problems
        live = self.live_inputs(config)
        for device in self.trigger_chain(config).unstarted:
            reaching = [
                (sender, name, any(pin in live for pin in wire.to if pin.device == device))
                for sender, wires in config.wiring.root.items()
                for name, wire in wires.items()
                if isinstance(wire, DigitalWire) and any(pin.device == device for pin in wire.to)
            ]
            if reaching and not any(carries for _, _, carries in reaching):
                sender, name, _ = reaching[0]
                msg = (
                    f"'{device}' is triggered by wire '{name}' of '{sender}', but this profile's timeline sends no"
                    " signal on it."
                )
                problems.add(SPIMIssueCode.PROFILE_TRIGGER_NOT_PLAYED, msg, "timelines", sender)
            else:
                msg = f"Nothing triggers '{device}': no wire from '{config.scan.pacer}' leads to it."
                problems.add(SPIMIssueCode.PROFILE_UNSTARTED, msg)
        return problems
