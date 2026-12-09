from unittest.mock import Mock, PropertyMock

import pytest
from vxl_drivers.axes.pi import PIE665Axis


def test_limits_checked_before_loading_the_sdk() -> None:
    with pytest.raises(ValueError, match="limit"):
        PIE665Axis("z", travel_um=100, lower_limit=60, upper_limit=40)


def test_invalid_axis_reports_available_axes_before_closing(gcs: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    def available_axes() -> list[str]:
        if not gcs.connected:
            raise ConnectionError("axes queried after disconnect")
        return ["A"]

    monkeypatch.setattr(type(gcs), "axes", PropertyMock(side_effect=available_axes), raising=False)
    with pytest.raises(ValueError, match=r"B.*A"):
        PIE665Axis("z", travel_um=100, com_port=3, axis="B")
    gcs.CloseConnection.assert_called_once_with()


def test_failed_initial_axis_query_releases_the_connection(gcs: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(type(gcs), "axes", PropertyMock(side_effect=OSError("axis query failed")), raising=False)
    with pytest.raises(OSError, match="axis query failed"):
        PIE665Axis("z", travel_um=100, com_port=3)
    gcs.CloseConnection.assert_called_once_with()


def test_dispose_twice_releases_one_connection(gcs: Mock) -> None:
    axis = PIE665Axis("z", travel_um=100, com_port=3, enable_servo=False)
    axis.dispose()
    axis.dispose()
    gcs.CloseConnection.assert_called_once_with()


def test_enabling_servo_retargets_to_the_measured_position(gcs: Mock) -> None:
    gcs.qSVO.return_value = {"A": False}
    gcs.qPOS.return_value = {"A": 41.2}
    gcs.qMOV.return_value = {"A": 80.0}
    axis = PIE665Axis("z", travel_um=100, com_port=3)
    try:
        gcs.SVO.assert_called_once_with("A", True)
        gcs.MOV.assert_called_once_with("A", 41.2)
    finally:
        axis.dispose()
