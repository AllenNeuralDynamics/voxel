from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel
from vxl_core.devices.axes.discrete.base import SlotName
from vxl_core.devices.signals.cards.ni import NiDaqmx
from vxl_core.devices.signals.on_demand.ni import NiOnDemandAO, NiOnDemandDO

from .pulse import PulseDiscreteAxis


class SlotSpec(BaseModel):
    """One slot's wiring: the output pin that selects it, and its label."""

    pin: str
    label: SlotName | None = None


class NiDiscreteAxis(PulseDiscreteAxis):
    """Select slots using a dedicated NI output task. Each slot pairs its pin with an optional label,
    for example ``{0: {pin: ao6, label: GFP}}``.

    Construction pulses slot zero and reserves all slot outputs on the card. The axis holds that reservation
    across moves and halts. Disposal resets the dedicated generator."""

    def __init__(
        self,
        device_id: str,
        *,
        hub: NiDaqmx,
        slots: Mapping[int | str, SlotSpec],
        slot_count: int | None = None,
        output: Literal["ao", "do"] = "ao",
        active: bool | float | None = None,
        inactive: bool | float | None = None,
    ) -> None:
        specs = {int(k): SlotSpec.model_validate(v) for k, v in slots.items()}
        terminals = {str(i): spec.pin for i, spec in specs.items()}
        if output == "ao":
            generator = NiOnDemandAO(device_id=f"{device_id}_od", hub=hub, ports=terminals)
        elif output == "do":
            generator = NiOnDemandDO(device_id=f"{device_id}_od", hub=hub, lines=terminals)
        else:
            raise ValueError(f"output must be 'ao' or 'do', got {output!r}")

        try:
            super().__init__(
                device_id=device_id,
                generator=generator,
                slots={i: s.label for i, s in specs.items()},
                slot_count=slot_count,
                active=active,
                inactive=inactive,
            )
        except Exception:
            generator.reset()
            raise
