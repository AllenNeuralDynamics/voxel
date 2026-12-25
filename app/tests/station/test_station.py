import datetime as dt
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

import pytest
from vxl_app.api.station import StationStatus
from vxl_app.db.base import RECORDS
from vxl_app.settings import HubSettings, StationComputer, StationSettings
from vxl_app.station.acquisitions import StationAcquisitionRecorder
from vxl_app.station.db import StationDatabase
from vxl_app.station.logs import LogJournal
from vxl_app.station.station import Station
from vxlib.domain.machine import MachineSettings, station_dir
from vxlib.domain.metadata import MetadataSchemaChoice, Operator
from vxlib.imaging import Transform
from vxlib.issues import NotFoundError, Problems, RejectedError
from vxlib.vector import Vec3D

from vxl.acquisition import Acquisition, Image, Visit
from vxl.devices.camera.base import resolve_storage
from vxl.instrument.base import Instrument
from vxl.instrument.config import InstrumentConfig
from vxl.instrument.state import InstrumentState
from vxl.machine import Machine

SCOPE = StationComputer(
    machine=MachineSettings(id="a123456789abcdefghjkmnpqrs"), station=StationSettings(name="scope", hub=HubSettings())
)

_TRANSFORM = Transform(
    Vec3D(z=0.0, y=0.0, x=0.0),
    (Vec3D(z=1.0, y=0.0, x=0.0), Vec3D(z=0.0, y=1.0, x=0.0), Vec3D(z=0.0, y=0.0, x=1.0)),
    (2, 4, 4),
)

_AXIS = "vxl.devices.axes.continuous.simulated.SimulatedLinearAxis"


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
                "target": "vxl.devices.camera.simulated.SimulatedCamera",
                "init": {
                    "frame_source": {"sensor_size_px": {"x": 64, "y": 64}, "pixel_size_um": {"x": 3.76, "y": 3.76}}
                },
            },
            "laser": {
                "target": "vxl.devices.light.simulated.SimulatedLaser",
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


def _recorder(db: StationDatabase, machine: Machine) -> StationAcquisitionRecorder:
    return StationAcquisitionRecorder(
        db, LogJournal(db.logs), resolve_root=lambda spec: resolve_storage(machine, spec).target
    )


@pytest.fixture
async def station(voxel_home: Path) -> AsyncIterator[Station]:
    del voxel_home
    machine = Machine(SCOPE.machine)
    with closing(StationDatabase(station_dir(SCOPE.id) / RECORDS)) as db:
        station = Station(SCOPE, machine, db, _recorder(db, machine))
        try:
            yield station
        finally:
            await station.close()


async def test_a_new_instrument_is_found_and_checked(station: Station) -> None:
    created = await station.create_instrument("bench", _TEMPLATE)

    assert created.ok, created.problems
    (created.home / "state.json").write_text("{")
    assert station.discover_instruments() == {"bench": {"id": created.rig.data["id"], "group": None}}
    assert not station.inspect("bench").ok
    (created.home / "rig.yaml").write_text("id: invalid")
    assert station.discover_instruments() == {"bench": {"id": None, "group": None}}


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

    assert station.session is not None
    assert station.session.info == info
    async with station.session.lend() as instrument:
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


async def test_only_recorder_startup_ends_acquisitions_left_open(voxel_home: Path) -> None:
    del voxel_home
    machine = Machine(SCOPE.machine)
    open_acquisition = Acquisition(
        id=uuid4(),
        operator=Operator(id="computer:ana", name="ana"),
        host="rig",
        created_at=dt.datetime.now(tz=dt.UTC),
        folder=PurePosixPath("runs/1"),
        instrument_config={"id": "bench"},
        instrument_state={"metadata_schema": MetadataSchemaChoice.imaging().model_dump(mode="json")},
        visits=[Visit(task="a", profile="main", channels={"main": {"camera": Image(transform=_TRANSFORM)}})],
    )
    path = station_dir(SCOPE.id) / RECORDS
    with closing(StationDatabase(path)) as db:
        await db.write(db.acquisitions.save, open_acquisition)

    with closing(StationDatabase(path)) as db:
        recorder = _recorder(db, machine)
        assert (await db.read(db.acquisitions.get, open_acquisition.id)).result is None
        await recorder.initialize()
        ended = await db.read(db.acquisitions.get, open_acquisition.id)
        assert ended.status == "interrupted"
        assert recorder.newest_acquisition.value == ended
