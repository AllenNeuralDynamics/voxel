from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from seqsweep.codes import ConfigIssueCode
from seqsweep.config import SeqSweepConfig
from seqsweep.seqsweep_config_model import SeqSweepSystemConfig

ACS = {"target": "seqsweep.devices.scan_controller.simulated.SimulatedScanController"}
CONFIGS = Path(__file__).parents[1] / "configs" / "defaults"


# A valid config returns no problems.
def test_config_with_the_role_device_has_no_problems():
    config = SeqSweepConfig(devices={"acs": ACS}, scan_controller="acs")
    assert not config.problems()


# The scan controller can be in a nodes: entry, not just devices:.
def test_role_device_may_run_in_a_node():
    config = SeqSweepConfig(nodes={"ws2": {"devices": {"acs": ACS}}}, scan_controller="acs")
    assert not config.problems()


# A bad config fails at load with code
def test_missing_role_device_is_rejected_at_load_with_code_and_place():
    with pytest.raises(ValidationError, match="Device 'missing' is not configured") as exc_info:
        SeqSweepConfig(devices={"acs": ACS}, scan_controller="missing")
    (error,) = exc_info.value.errors()
    assert error["type"] == ConfigIssueCode.SCAN_CONTROLLER_MISSING
    assert error["loc"] == ("scan_controller",)


# problems() returns one problem with the right code, location and message.
def test_problems_reports_the_missing_role_device():
    config = SeqSweepConfig.model_construct(scan_controller="missing", devices={}, nodes={}, parts={})
    (problem,) = config.problems()
    assert problem.code == ConfigIssueCode.SCAN_CONTROLLER_MISSING
    assert problem.loc == ("scan_controller",)
    assert problem.msg == "Device 'missing' is not configured."


def test_scan_controller_is_required():
    with pytest.raises(ValidationError, match="scan_controller"):
        SeqSweepConfig(devices={"acs": ACS})  # type: ignore[call-arg]


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError, match="extra_forbidden"):
        SeqSweepConfig(devices={"acs": ACS}, scan_controller="acs", cameras=["cam"])  # type: ignore[call-arg]


@pytest.mark.parametrize("name", ["seqsweep", "seqsweep_simulated"])
def test_shipped_defaults_load_with_a_rig_section(name: str):
    data = yaml.safe_load((CONFIGS / name / "default.yml").read_text())
    config = SeqSweepSystemConfig(**data, logging={"version": 1})
    assert config.rig.scan_controller in config.rig.all_devices


def test_the_old_hal_section_is_not_accepted():
    data = yaml.safe_load((CONFIGS / "seqsweep_simulated" / "default.yml").read_text())
    data["hal"] = data.pop("rig")
    with pytest.raises(ValidationError, match="rig"):
        SeqSweepSystemConfig(**data, logging={"version": 1})
