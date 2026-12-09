"""Stream frames into multiscale OME-Zarr datasets on local storage or S3."""

from vxlib.vector import UIVec2D, UIVec3D, UVec3D

from .dataset import Compression, DownscaleType, Dtype, ScaleLevel
from .storage import DirectS3, Local, S3Store, StagedS3, StagingConfig, Storage
from .writer import BatchMetrics, OMEZarrWriter, WriterConfig, WriterSettings

__all__ = [
    "BatchMetrics",
    "Compression",
    "DirectS3",
    "DownscaleType",
    "Dtype",
    "Local",
    "OMEZarrWriter",
    "S3Store",
    "ScaleLevel",
    "StagedS3",
    "StagingConfig",
    "Storage",
    "UIVec2D",
    "UIVec3D",
    "UVec3D",
    "WriterConfig",
    "WriterSettings",
]
