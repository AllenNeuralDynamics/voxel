from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from seqsweep.codes import ConfigIssueCode
from seqsweep.config import SeqSweepConfig
from seqsweep.seqsweep import SeqSweep
from seqsweep.seqsweep_config_model import SeqSweepSystemConfig

from .support import make_rig

ACS = {"target": "seqsweep.devices.scan_controller.simulated.SimulatedScanController"}
Z = {
    "target": "seqsweep.devices.z_stage.simulated.SimulatedZStage",
    "init": {
        "limits_um": [3000, 7000],
        "park_um": 7000,
        "settle_s": 0,
        "motion_timeout_s": 60,
        "initial_velocity_mm_s": 1.0,
    },
}
CONFIGS = Path(__file__).parents[1] / "configs" / "defaults"


# A valid config returns no problems.
def test_config_with_the_role_device_has_no_problems():
    config = SeqSweepConfig(devices={"acs": ACS, "z": Z}, scan_controller="acs", z_stage="z")
    assert not config.problems()


# The scan controller can be in a nodes: entry, not just devices:.
def test_role_device_may_run_in_a_node():
    config = SeqSweepConfig(nodes={"ws2": {"devices": {"acs": ACS, "z": Z}}}, scan_controller="acs", z_stage="z")
    assert not config.problems()


# A bad config fails at load with code
def test_missing_role_device_is_rejected_at_load_with_code_and_place():
    with pytest.raises(ValidationError, match="Device 'missing' is not configured") as exc_info:
        SeqSweepConfig(devices={"acs": ACS, "z": Z}, scan_controller="missing", z_stage="z")
    (error,) = exc_info.value.errors()
    assert error["type"] == ConfigIssueCode.SCAN_CONTROLLER_MISSING
    assert error["loc"] == ("scan_controller",)


# problems() returns one problem with the right code, location and message.
def test_problems_reports_the_missing_role_device():
    config = SeqSweepConfig.model_construct(
        scan_controller="missing", z_stage="z", devices={"z": Z}, nodes={}, parts={}
    )
    (problem,) = config.problems()
    assert problem.code == ConfigIssueCode.SCAN_CONTROLLER_MISSING
    assert problem.loc == ("scan_controller",)
    assert problem.msg == "Device 'missing' is not configured."


def test_scan_controller_is_required():
    with pytest.raises(ValidationError, match="scan_controller"):
        SeqSweepConfig(devices={"acs": ACS, "z": Z}, z_stage="z")  # type: ignore[call-arg]


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError, match="extra_forbidden"):
        SeqSweepConfig(devices={"acs": ACS, "z": Z}, scan_controller="acs", z_stage="z", cameras=["cam"])  # type: ignore[call-arg]


@pytest.mark.parametrize("name", ["seqsweep", "seqsweep_simulated"])
def test_shipped_defaults_load_with_a_rig_section(name: str):
    data = yaml.safe_load((CONFIGS / name / "default.yml").read_text())
    config = SeqSweepSystemConfig(**data, logging={"version": 1})
    assert config.rig.scan_controller in config.rig.all_devices
    assert config.rig.z_stage in config.rig.all_devices


def test_the_old_hal_section_is_not_accepted():
    data = yaml.safe_load((CONFIGS / "seqsweep_simulated" / "default.yml").read_text())
    data["hal"] = data.pop("rig")
    with pytest.raises(ValidationError, match="rig"):
        SeqSweepSystemConfig(**data, logging={"version": 1})


def test_missing_z_stage_device_is_rejected_at_load_with_code_and_place():
    with pytest.raises(ValidationError, match="Device 'missing' is not configured") as exc_info:
        SeqSweepConfig(devices={"acs": ACS, "z": Z}, scan_controller="acs", z_stage="missing")
    (error,) = exc_info.value.errors()
    assert error["type"] == ConfigIssueCode.Z_STAGE_MISSING
    assert error["loc"] == ("z_stage",)


def test_problems_reports_the_missing_z_stage_device():
    config = SeqSweepConfig.model_construct(
        scan_controller="acs", z_stage="missing", devices={"acs": ACS}, nodes={}, parts={}
    )
    (problem,) = config.problems()
    assert problem.code == ConfigIssueCode.Z_STAGE_MISSING
    assert problem.loc == ("z_stage",)


def test_problems_reports_every_missing_role_at_once():
    config = SeqSweepConfig.model_construct(scan_controller="a", z_stage="z", devices={}, nodes={}, parts={})
    codes = {problem.code for problem in config.problems()}
    assert codes == {ConfigIssueCode.SCAN_CONTROLLER_MISSING, ConfigIssueCode.Z_STAGE_MISSING}


def test_z_stage_is_required():
    with pytest.raises(ValidationError, match="z_stage"):
        SeqSweepConfig(devices={"acs": ACS, "z": Z}, scan_controller="acs")  # type: ignore[call-arg]


@pytest.mark.parametrize("name", ["seqsweep", "seqsweep_simulated"])
def test_shipped_defaults_set_the_z_stage_timing_explicitly(name: str):
    rig = yaml.safe_load((CONFIGS / name / "default.yml").read_text())["rig"]
    z_init = rig["devices"][rig["z_stage"]]["init"]
    assert z_init["settle_s"] >= 0
    assert z_init["motion_timeout_s"] > 0
    assert z_init["initial_velocity_mm_s"] > 0


def _simulated_data() -> dict:
    return yaml.safe_load((CONFIGS / "seqsweep_simulated" / "default.yml").read_text())


def test_the_router_server_ports_must_be_in_the_config():
    data = _simulated_data()
    del data["router_server_kwargs"]
    with pytest.raises(ValidationError, match="router_server_kwargs"):
        SeqSweepSystemConfig(**data, logging={"version": 1})


@pytest.mark.parametrize("port", ["rpc_port", "broadcast_port"])
def test_each_router_server_port_must_be_in_the_config(port: str):
    data = _simulated_data()
    del data["router_server_kwargs"][port]
    with pytest.raises(ValidationError, match=port):
        SeqSweepSystemConfig(**data, logging={"version": 1})


def test_the_abort_timeout_is_a_rig_setting_that_defaults_to_five_seconds_and_can_be_set():
    data = _simulated_data()
    assert "abort_timeout_s" not in data["rig"]  # the shipped configs leave it to the default
    assert SeqSweepSystemConfig(**data, logging={"version": 1}).rig.abort_timeout_s == 5.0
    assert make_rig().abort_timeout_s == 5.0
    assert make_rig(abort_timeout_s=2.5).abort_timeout_s == 2.5


@pytest.mark.parametrize("value", [0, -1.0, float("inf"), float("nan")])
def test_the_abort_timeout_must_be_positive_and_finite(value: float):
    with pytest.raises(ValidationError, match="abort_timeout_s"):
        make_rig(abort_timeout_s=value)


def test_the_startup_timeout_is_set_in_the_shipped_default_and_can_be_changed():
    default = yaml.safe_load((CONFIGS / "seqsweep" / "default.yml").read_text(encoding="utf-8"))
    assert default["rig"]["startup_timeout_s"] == 120
    assert make_rig().startup_timeout_s == 120.0
    assert make_rig(startup_timeout_s=2.5).startup_timeout_s == 2.5


@pytest.mark.parametrize("value", [0, -1.0, float("inf"), float("nan")])
def test_the_startup_timeout_must_be_positive_and_finite(value: float):
    with pytest.raises(ValidationError, match="startup_timeout_s"):
        make_rig(startup_timeout_s=value)


@pytest.mark.parametrize("name", ["seqsweep", "seqsweep_simulated"])
def test_shipped_defaults_name_the_z_calls_a_gui_can_make(name: str):
    path = CONFIGS / name / "default.yml"
    named = yaml.safe_load(path.read_text(encoding="utf-8"))["router_server_api"]["named_calls"]
    calls = {call["attr_name"] for call in named.values()}
    assert {"z_move_abs", "z_park", "z_velocity", "z_set_velocity"} <= calls


@pytest.mark.parametrize("name", ["seqsweep", "seqsweep_simulated"])
def test_every_named_call_is_a_method_of_seqsweep(name: str):
    path = CONFIGS / name / "default.yml"
    named = yaml.safe_load(path.read_text(encoding="utf-8"))["router_server_api"]["named_calls"]
    for call in named.values():
        assert callable(getattr(SeqSweep, call["attr_name"], None)), call["attr_name"]


XY_CALLS = {"xy_move_abs", "xy_move_rel", "xy_go_home", "xy_await_movement", "xy_position", "xy_status"}


@pytest.mark.parametrize("name", ["seqsweep", "seqsweep_simulated"])
def test_shipped_defaults_name_the_xy_calls_with_the_xy_prefix(name: str):
    path = CONFIGS / name / "default.yml"
    named = yaml.safe_load(path.read_text(encoding="utf-8"))["router_server_api"]["named_calls"]
    calls = {call["attr_name"] for call in named.values()}
    assert calls >= XY_CALLS
    assert not {call for call in calls if call.startswith("stage_")}  # the old names are gone


def test_seqsweep_has_the_xy_calls_and_not_the_old_names():
    assert all(callable(getattr(SeqSweep, call, None)) for call in XY_CALLS)
    assert not [name for name in dir(SeqSweep) if name.startswith("stage_")]
