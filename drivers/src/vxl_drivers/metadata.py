"""The metadata types of the instruments that these drivers serve. Each is a type of the lab: write its schema file
with ``python -m vxl_drivers.metadata``, then add it to the hub with ``vxl hub import FILE``."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from vxlib.domain.metadata import ImagingMetadata, save_schema

AnatomicalDirectionX = Literal["Anterior_to_posterior", "Posterior_to_anterior"]
AnatomicalDirectionY = Literal["Inferior_to_superior", "Superior_to_inferior"]
AnatomicalDirectionZ = Literal["Left_to_right", "Right_to_left"]


class Chamber(BaseModel):
    """The chamber that holds the specimen: its immersion medium, and the refractive index of that medium."""

    medium: str = "other"
    refractive_index: float = 1.33


class AnatomicalDirections(BaseModel):
    """The anatomical direction of the specimen along each stage axis."""

    x: AnatomicalDirectionX = "Anterior_to_posterior"
    y: AnatomicalDirectionY = "Inferior_to_superior"
    z: AnatomicalDirectionZ = "Left_to_right"


class ExaspimMetadata(ImagingMetadata):
    """The metadata of 1 exaSPIM light-sheet imaging of a specimen. The specimen is the task's, in the lab's records."""

    model_config = ConfigDict(title="exaSPIM imaging")

    experimenters: list[str] = Field(default=[], description="Experimenter name(s)")
    chamber: Chamber = Chamber()
    anatomical_directions: AnatomicalDirections = AnatomicalDirections()


SCHEMA_FILES = {ExaspimMetadata: "exaspim.schema.json"}
"""The schema file of each type, next to this module."""


if __name__ == "__main__":
    for cls, name in SCHEMA_FILES.items():
        save_schema(cls, Path(__file__).with_name(name))


__all__ = ["SCHEMA_FILES", "AnatomicalDirections", "Chamber", "ExaspimMetadata"]
