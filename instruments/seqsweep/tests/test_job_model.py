"""The Z stack of a job: it starts at the bottom plane, nearest the sample, and each plane is further up."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from seqsweep.job_model import ScanJob

EXAMPLES = Path(__file__).parents[1] / "examples"
JOB: dict[str, Any] = {
    "chambers": [1],
    "scan_start_mm": 125.0,
    "scan_end_mm": 178.75,
    "scan_margin_mm": 6.0,
    "line_rate_hz": 470000,
    "base_z_um": 5000,
}


def test_a_single_plane_is_at_the_base():
    assert ScanJob(**JOB).z_positions_um == [5000]


def test_the_planes_start_at_the_bottom_and_go_up_by_the_step():
    job = ScanJob(**JOB, num_z_planes=4, z_step_um=500)
    assert job.z_positions_um == [5000, 5500, 6000, 6500]  # larger Z is further from the sample


def test_the_first_plane_is_the_lowest_and_the_last_the_highest():
    planes = ScanJob(**JOB, num_z_planes=3, z_step_um=250).z_positions_um
    assert planes[0] == min(planes)
    assert planes[-1] == max(planes)


def test_a_stack_needs_a_positive_step():
    with pytest.raises(ValidationError, match="needs a positive z_step_um"):
        ScanJob(**JOB, num_z_planes=3, z_step_um=0)


def test_a_negative_step_is_refused():
    with pytest.raises(ValidationError, match="z_step_um"):
        ScanJob(**JOB, num_z_planes=3, z_step_um=-500)


def test_at_least_one_plane_is_needed():
    with pytest.raises(ValidationError, match="num_z_planes"):
        ScanJob(**JOB, num_z_planes=0)


def test_the_base_plane_is_required():
    job = {key: value for key, value in JOB.items() if key != "base_z_um"}
    with pytest.raises(ValidationError, match="base_z_um"):
        ScanJob(**job)


def test_the_example_job_loads():
    data = yaml.safe_load((EXAMPLES / "seqsweep_dummy_job.yml").read_text())
    assert ScanJob.model_validate(data).z_positions_um
