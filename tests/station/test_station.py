import datetime as dt
import logging
from collections.abc import AsyncIterator
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

import pytest
from vxl_core.acquisition import Acquisition, Image, Operator, Visit
from vxl_core.errors import NotFoundError, RejectedError
from vxl_core.instrument.base import Instrument
from vxl_core.instrument.config import InstrumentConfig
from vxl_core.instrument.state import InstrumentState
from vxl_core.storage import StorageSpec
from vxlib.issues import Problems
from vxlib.vector import Transform, Vec3D

from vxl.settings import LabSettings, StationSettings, VoxelSettings
from vxl.station.station import Station, StationStatus

SCOPE = VoxelSettings(id="a123456789abcdefghjkmnpqrs", lab=LabSettings(), station=StationSettings(name="scope"))

_TRANSFORM = Transform(
    Vec3D(z=0.0, y=0.0, x=0.0),
    (Vec3D(z=1.0, y=0.0, x=0.0), Vec3D(z=0.0, y=1.0, x=0.0), Vec3D(z=0.0, y=0.0, x=1.0)),
    (2, 4, 4),
)

_AXIS = "vxl_core.devices.axes.continuous.simulated.SimulatedLinearAxis"


class _State(InstrumentState, frozen=True):
    def problems(self, config: InstrumentConfig) -> Problems:
        """No rules of its own: only the rig's."""
        return config.problems()


class _Kind(Instrument[InstrumentConfig, _State]):
    """A kind of instrument with the base config and a state with no rules."""


_TEMPLATE: dict[str, Any] = {
    "rig": {
        "target": f"{__name__}._Kind",
        "devices": {
            "camera": {
                "target": "vxl_core.devices.camera.simulated.SimulatedCamera",
                "init": {
                    "frame_source": {"sensor_size_px": {"x": 64, "y": 64}, "pixel_size_um": {"x": 3.76, "y": 3.76}}
                },
            },
            "laser": {
                "target": "vxl_core.devices.light.simulated.SimulatedLaser",
                "init": {"wavelength": 488},
            },
            **{
                f"{axis}_axis": {"target": _AXIS, "init": {"lower": 0, "upper": 1000, "speed": 100_000}}
                for axis in "xyz"
            },
        },
        "stage": {"x": {"device": "x_axis"}, "y": {"device": "y_axis"}, "z": {"device": "z_axis"}},
        "optics": {
            "laser": {"to": "specimen"},
            "specimen": {"to": "camera"},
            "camera": {"width": {"y": 1}, "height": {"x": -1}},
        },
    },
    "default": {"profiles": {"main": {"channels": {"main": {"camera": "laser"}}}}},
}


@pytest.fixture(autouse=True)
def voxel_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    home = tmp_path / ".voxel"
    monkeypatch.setenv("VOXEL_HOME", str(home))
    return home


@pytest.fixture
async def station(voxel_home: Path) -> AsyncIterator[Station]:
    del voxel_home
    station = Station(SCOPE)
    try:
        yield station
    finally:
        await station.close()


async def test_a_new_instrument_is_found_and_checked(station: Station) -> None:
    created = await station.create_instrument("bench", _TEMPLATE)

    assert created.ok, created.problems
    found = station.discover_instruments()
    assert set(found) == {"bench"}
    assert found["bench"].ok


async def test_a_session_shows_the_open_instrument_and_closes(station: Station) -> None:
    await station.create_instrument("bench", _TEMPLATE)

    info = await station.open_session("bench")

    state = station.view.value
    assert state.status is StationStatus.ACTIVE
    assert state.session is not None
    view = state.session.instrument
    assert set(view.devices) == {"camera", "laser", "x_axis", "y_axis", "z_axis"}
    assert view.activities == ()
    assert view.config.target.endswith("._Kind")

    async with station.instrument(info.id) as instrument:
        await instrument.set_device_properties("camera", {"exposure_time_ms": 12.5})
    session = station.view.value.session
    assert session is not None
    assert session.instrument.devices["camera"].props["exposure_time_ms"].value == 12.5

    await station.close_session(info.id)
    assert station.view.value.status is StationStatus.IDLE


async def test_a_name_that_cannot_be_a_folder_is_refused(station: Station) -> None:
    with pytest.raises(RejectedError, match="may use only letters"):
        await station.open_session("bad name!")

    assert station.view.value.status is StationStatus.IDLE


async def test_a_session_that_fails_to_open_leaves_the_station_idle(station: Station) -> None:
    rig = {
        **_TEMPLATE["rig"],
        "stage": {"x": {"device": "camera"}, "y": {"device": "y_axis"}, "z": {"device": "z_axis"}},
    }
    await station.create_instrument("bench", {"rig": rig, "default": _TEMPLATE["default"]})

    with pytest.raises(Exception, match="'camera' is an area camera, not a linear axis"):
        await station.open_session("bench")

    state = station.view.value
    assert state.status is StationStatus.IDLE
    assert state.fault is not None
    assert (state.fault.code, state.fault.msg) == ("request.not_ready", "The session did not open.")


async def test_opening_an_instrument_that_does_not_exist_is_not_found(station: Station) -> None:
    with pytest.raises(NotFoundError, match="No instrument 'nope'"):
        await station.open_session("nope")


async def test_opening_the_station_keeps_its_log_and_ends_acquisitions_left_open(station: Station) -> None:
    open_acquisition = Acquisition(
        id=uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
        host="rig",
        created_at=dt.datetime.now(tz=dt.UTC),
        storage=StorageSpec(),
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": "bench"},
        instrument_state={},
        visits=[Visit(task="a", profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}})],
    )
    await station.records.acquisitions.save(open_acquisition)

    assert await station.open() == [open_acquisition.id]
    assert (await station.records.acquisitions.get(open_acquisition.id)).status == "interrupted"
    logging.getLogger("vxl.test_station").warning("kept")
    await station.records.logs.mark()  # wait until the line is stored
    assert "kept" in [entry.message for entry in await station.records.logs.tail()]
