"""The state of a SPIM instrument: what the operator edits, saved in ``state.json``."""

from collections.abc import Iterator, Mapping, Sequence
from typing import Annotated, TypedDict

from ome_zarr_writer import Compression, DownscaleType, ScaleLevel, WriterSettings
from pydantic import Field, PositiveFloat
from vxlib.issues import KeyPath, Problems

from vxl.devices.base import DeviceId
from vxl.instrument.config import InstrumentConfig, NotDefault
from vxl.instrument.state import InstrumentState, PositionRule, ProfileFields, ProfileId, StageFollowRule

from .codes import SPIMIssueCode
from .config import SPIMConfig, SPIMProfile
from .task import SPIMTask, TaskDefaults


class WriterFields(TypedDict, total=False):
    """The fields of the :class:`WriterSettings` that an edit may change, each one optional."""

    max_level: ScaleLevel
    shard_frame_chunks: int
    batch_frames: int
    compression: Compression
    downscale_type: DownscaleType
    target_shard_gb: float


class SPIMProfileFields(ProfileFields, total=False):
    """The fields of a SPIM profile that an update may change, each one optional."""

    spacing: PositiveFloat


class SPIMState(InstrumentState, frozen=True):
    """The state of a SPIM instrument, which the app saves in `state.json` in the instrument's folder. `default.yaml`
    holds the same fields, except `plan`, the tasks to run."""

    task: TaskDefaults
    writer: WriterSettings = Field(default_factory=WriterSettings)
    profiles: Mapping[ProfileId, SPIMProfile] = Field(min_length=1)
    plan: Annotated[Sequence[SPIMTask], NotDefault] = Field(default_factory=list)

    def position_rules(self) -> Iterator[tuple[KeyPath, Mapping[DeviceId, PositionRule]]]:
        yield from super().position_rules()
        for index, task in enumerate(self.plan):
            yield ("plan", index, "positions"), task.positions

    def problems(self, config: InstrumentConfig) -> Problems:
        if not isinstance(config, SPIMConfig):
            raise TypeError(f"a SPIMState is for a SPIMConfig, not a {type(config).__name__}")
        problems = self.task.problems(config).under("task")
        problems += super().problems(config)
        problems += self._follow_problems(config)
        for index, task in enumerate(self.plan):
            problems += task.problems(config).under("plan", index)
            for device in sorted(task.positions.keys() - self.positions.keys()):
                msg = f"'{device}' has no instrument position for task '{task.id}' to override."
                problems.add(SPIMIssueCode.TASK_POSITION_UNEXPECTED, msg, "plan", index, "positions", device)
        return problems

    def _follow_problems(self, config: SPIMConfig) -> Problems:
        """Each device that follows the axis that a capture moves."""
        problems = Problems()
        for path, rules in self.position_rules():
            for device, rule in rules.items():
                if isinstance(rule, StageFollowRule) and rule.axis == config.scan.axis:
                    msg = f"A capture moves '{rule.axis}', so '{device}' cannot follow it. Follow a tiled axis."
                    problems.add(SPIMIssueCode.POSITIONS_FOLLOWS_SCAN_AXIS, msg, *path, device, "axis")
        return problems
