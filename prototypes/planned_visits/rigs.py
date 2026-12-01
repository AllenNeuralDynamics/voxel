"""Test rigs for `notes/design/planned-visits.md`: 1 rig for each camera geometry, each built from a shipped simulated
template with a few edits, so that it opens on any computer.

| Rig | From | Edit |
| --- | --- | --- |
| square | `z-step.yaml` | none: the camera is square to the stage, z steps |
| turned | `z-step.yaml` | the camera turned 30° about its own axis |
| oblique | `x-sweep-oblique.yaml` | none: the frame slants at 45° in x and z, x sweeps |
| open_top | `x-sweep-oblique.yaml` | the frame slants the other way (+x, -z), as a view from below |
| line_scan | `x-sweep-oblique.yaml` | a line camera (1 row) along the sweep: out of SPIM's scope, kept as a check |
| dual_view | `z-step-4-cameras.yaml` | cameras 1 and 3 slant at +45° in x and z, cameras 2 and 4 at -45° |
| mixed | `z-step-4-cameras.yaml` | camera 3: another sensor (2048 by 2048 px of 6.5 µm); camera 4: a shifted region |
| zoom | `z-step.yaml` | a zoom changer (1 or 2 times) after the objective, that follows the stage along x |
"""

import copy
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vxl._utils.files import load_editable_yaml

TEMPLATES = Path("instruments/src/vxl_instruments/spim/templates")

type Data = dict[str, Any]


@dataclass(frozen=True)
class Rig:
    """A test rig: its name, the template it starts from, and the edit that makes it."""

    name: str
    template: str
    edit: Callable[[Data], None]

    def data(self) -> Data:
        """The rig's instrument file, as plain data."""
        data: Data = json.loads(json.dumps(load_editable_yaml(TEMPLATES / self.template)))
        self.edit(data)
        return copy.deepcopy(data)

    @classmethod
    def all(cls) -> list["Rig"]:
        return [
            cls("square", "z-step.yaml", cls._none),
            cls("turned", "z-step.yaml", cls._turned),
            cls("oblique", "x-sweep-oblique.yaml", cls._none),
            cls("open_top", "x-sweep-oblique.yaml", cls._open_top),
            cls("line_scan", "x-sweep-oblique.yaml", cls._line_scan),
            cls("dual_view", "z-step-4-cameras.yaml", cls._dual_view),
            cls("mixed", "z-step-4-cameras.yaml", cls._mixed),
            cls("zoom", "z-step.yaml", cls._zoom),
        ]

    @staticmethod
    def _none(_data: Data) -> None:
        return

    @staticmethod
    def _turned(data: Data) -> None:
        data["rig"]["optics"]["camera"] = {"width": {"x": 0.5, "y": 0.8660254}, "height": {"x": -0.8660254, "y": 0.5}}

    @staticmethod
    def _open_top(data: Data) -> None:
        data["rig"]["optics"]["camera"] = {"width": {"y": 1}, "height": {"x": 1, "z": -1}}

    @staticmethod
    def _line_scan(data: Data) -> None:
        data["rig"]["optics"]["camera"] = {"width": {"y": 1}, "height": {"x": 1}}
        source = data["rig"]["devices"]["camera"]["init"]["frame_source"]
        source["sensor_size_px"] = {"x": 4096, "y": 1}

    @staticmethod
    def _dual_view(data: Data) -> None:
        optics = data["rig"]["optics"]
        for camera, sign in (("cam_1", 1), ("cam_2", -1), ("cam_3", 1), ("cam_4", -1)):
            optics[camera] = {"width": {"y": 1}, "height": {"x": 1, "z": sign}}

    @staticmethod
    def _mixed(data: Data) -> None:
        source = data["rig"]["devices"]["cam_3"]["init"]["frame_source"]
        source["sensor_size_px"] = {"x": 2048, "y": 2048}
        source["pixel_size_um"] = {"x": 6.5, "y": 6.5}
        for profile in data["default"]["profiles"].values():
            if "cam_4" in str(profile["channels"]):
                profile["fov"] = {"cam_4": {"x": 1000, "y": 600, "w": 3000, "h": 2000}}

    @staticmethod
    def _zoom(data: Data) -> None:
        rig = data["rig"]
        rig["parts"]["zoom_1x"] = {"target": "vxl.parts.Objective", "magnification": 1.0}
        rig["parts"]["zoom_2x"] = {"target": "vxl.parts.Objective", "magnification": 2.0}
        rig["devices"]["zoom"] = {
            "target": "vxl.devices.axes.simulated.SimulatedDiscreteAxis",
            "init": {"slots": {"0": "zoom_1x", "1": "zoom_2x"}},
        }
        after = rig["optics"]["objective"]["to"]
        rig["optics"]["objective"] = {"to": "zoom"}
        rig["optics"]["zoom"] = {"to": after}
        data["default"]["positions"]["zoom"] = {"axis": "x", "order": ["zoom_1x", "zoom_2x"], "at": [0], "margin": 100}
