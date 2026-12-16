"""A failed ACS start must raise its own error, and still switch the axes off and close the connection."""

from unittest.mock import MagicMock

import pytest
from seqsweep.devices.scan_controller.acs import AcsController
from seqsweep.devices.scan_controller.acs_model import AcsControllerConfig

CONFIG = {
    "communication_option": "simulator",
    "axis_x": 0,
    "axis_y": 1,
    "scan_buffer": 3,
    "home_buffer": 4,
    "lci_off_buffer": 5,
    "d_buffer": 64,
    "line_pulse_width_ms": 1.0,
    "scan_accel": 100.0,
    "scan_decel": 100.0,
    "home_mm": (0.0, 0.0),
    "home_tolerance_mm": 0.1,
    "limits_mm": {"x": (0.0, 200.0), "y": (0.0, 200.0)},
}


def test_failed_start_raises_the_original_error_and_still_closes(monkeypatch: pytest.MonkeyPatch):
    sp = MagicMock()
    sp.OpenCommSimulator.return_value = 1
    sp.Enable.side_effect = RuntimeError("enable failed")  # the start breaks after the connection is open
    sp.RunBuffer.side_effect = RuntimeError("buffer not loaded")  # so dispose() also fails: the LCI-off buffer is empty
    monkeypatch.setattr(AcsController, "_import_library", staticmethod(lambda: sp))

    with pytest.raises(RuntimeError, match="enable failed"):  # not the ExceptionGroup from dispose()
        AcsController("acs", move_velocity_mm_s=50, motion_timeout_s=1, **CONFIG)

    assert sp.Disable.call_count == 2  # both axes switched off
    sp.CloseComm.assert_called_once()  # and the connection released


def test_dispose_stops_and_switches_off_but_does_not_home(monkeypatch: pytest.MonkeyPatch):
    sp = MagicMock()
    sp.OpenCommSimulator.return_value = 1
    sp.UploadBuffer.return_value = ""  # an empty D-Buffer: the start declares the LCI struct in it
    sp.GetProgramError.return_value = 0  # every buffer compiles
    sp.GetProgramState.return_value = 0  # no buffer running
    sp.GetMotorState.return_value = 0  # both axes stopped
    monkeypatch.setattr(AcsController, "_import_library", staticmethod(lambda: sp))
    acs = AcsController("acs", move_velocity_mm_s=50, motion_timeout_s=1, **CONFIG)
    sp.RunBuffer.reset_mock()  # ignore the buffers run during the start

    acs.dispose()

    run_buffers = [call.args[1] for call in sp.RunBuffer.call_args_list]
    assert run_buffers == [CONFIG["lci_off_buffer"]]  # laser off only: the home buffer is not run
    assert sp.Disable.call_count == 2
    sp.CloseComm.assert_called_once()


def test_the_controller_reports_home_and_how_close_counts_as_home(monkeypatch: pytest.MonkeyPatch):
    sp = MagicMock()
    sp.OpenCommSimulator.return_value = 1
    sp.UploadBuffer.return_value = ""
    sp.GetProgramError.return_value = 0
    monkeypatch.setattr(AcsController, "_import_library", staticmethod(lambda: sp))
    acs = AcsController("acs", move_velocity_mm_s=50, motion_timeout_s=1, **{**CONFIG, "home_tolerance_mm": 0.25})
    assert acs.home_tolerance_mm == 0.25


@pytest.mark.parametrize("bad", [0, -0.1, float("inf"), float("nan")])
def test_the_home_tolerance_must_be_positive_and_finite(bad: float):
    with pytest.raises(ValueError, match="home_tolerance_mm"):
        AcsControllerConfig.model_validate({**CONFIG, "home_tolerance_mm": bad})


def test_the_home_tolerance_is_required():
    settings = {name: value for name, value in CONFIG.items() if name != "home_tolerance_mm"}
    with pytest.raises(ValueError, match="home_tolerance_mm"):
        AcsControllerConfig.model_validate(settings)
