import datetime as dt
from pathlib import Path, PurePosixPath

import pytest
from cloudpathlib import S3Path
from ome_zarr_writer import DirectS3, Local, StagedS3
from vxlib.domain.machine import MachineSettings
from vxlib.domain.storage import PathTemplate
from vxlib.s3 import AnonymousCredentials, EnvCredentials, S3Store
from vxlib.schema import new_id

from vxl.devices.camera.base import CameraSizing, describe_image_location, resolve_storage
from vxl.machine import Machine
from vxl.storage import (
    LocalLocation,
    LocationRole,
    ObjectLocation,
    RemoteTarget,
    StorageSpace,
    StorageSpec,
    StoreAddress,
)


def test_local_image_identifies_its_writer_from_the_machine_section(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    computer_id = new_id()
    # Device processes can read their own settings even when another section is invalid.
    (tmp_path / "voxel.yaml").write_text(f"machine:\n  id: {computer_id}\nstation: {{}}\n")
    machine = Machine(MachineSettings.load())
    target = machine.store / "run" / "left.ome.zarr"
    location = describe_image_location(machine, StorageSpec(), target)

    assert isinstance(location, LocalLocation)
    assert location.computer_id == computer_id
    assert location.host == machine.hostname()
    assert location.path == str(target)
    assert LocalLocation.model_validate_json(location.model_dump_json()) == location


def test_standalone_and_older_local_images_have_no_invented_id(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    machine = Machine(MachineSettings.load())
    location = describe_image_location(machine, StorageSpec(), tmp_path / "left.ome.zarr")
    assert isinstance(location, LocalLocation)
    assert location.computer_id is None
    assert LocalLocation.model_validate(location.model_dump(exclude={"computer_id"})) == location


def test_resolve_local_storage(tmp_path) -> None:
    machine = Machine(MachineSettings(store=tmp_path / "store", scratch=tmp_path / "scratch"))
    spec = StorageSpec()

    resolved = resolve_storage(machine, spec, PurePosixPath("experiment/run/tile/profile/channel"))

    assert isinstance(resolved, Local)
    assert resolved.target == tmp_path / "store/experiment/run/tile/profile/channel"


def _machine(tmp_path, **credentials) -> Machine:
    """A computer that gives keys of its own for the stores named in ``credentials``."""
    settings = MachineSettings(store=tmp_path / "store", scratch=tmp_path / "scratch", store_credentials=credentials)
    return Machine(settings)


def test_object_storage_uses_the_runs_endpoint_and_this_computers_keys(tmp_path) -> None:
    """A node computer has no hub settings: the endpoint and region come with the run, the keys from the computer."""
    machine = _machine(tmp_path, vast=AnonymousCredentials())
    address = StoreAddress(endpoint="http://10.128.113.13", region="aind")
    target = RemoteTarget(store="vast", root="buffer/prefix", address=address)

    resolved = resolve_storage(machine, StorageSpec(remote=target), PurePosixPath("experiment/run/tile/488"))

    assert isinstance(resolved, DirectS3)
    assert resolved.store == S3Store(endpoint="http://10.128.113.13", region="aind", credentials=AnonymousCredentials())
    assert str(resolved.target) == "s3://buffer/prefix/experiment/run/tile/488"


def test_a_store_without_keys_of_its_own_uses_the_environment(tmp_path) -> None:
    machine = _machine(tmp_path)
    spec = StorageSpec(remote=RemoteTarget(store="vast", root="buffer/prefix", stage=True, address=StoreAddress()))

    resolved = resolve_storage(machine, spec, PurePosixPath("experiment/run/tile/488"))

    assert isinstance(resolved, StagedS3)
    assert resolved.store == S3Store(credentials=EnvCredentials())
    assert resolved.scratch == tmp_path / "scratch/experiment/run/tile/488"


def test_a_writer_refuses_a_target_with_no_store_address(tmp_path) -> None:
    """Without its address, a target would go to AWS with this computer's keys."""
    spec = StorageSpec(remote=RemoteTarget(store="vast", root="buffer/prefix"))

    with pytest.raises(ValueError, match="has no address"):
        resolve_storage(_machine(tmp_path), spec)


def test_describe_staged_object_dataset_location_uses_destination(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(Machine, "hostname", staticmethod(lambda: "camera-1"))
    machine = _machine(tmp_path)
    spec = StorageSpec(
        remote=RemoteTarget(store="vast", root="buffer/prefix", stage=True),
    )
    target = S3Path("s3://buffer/prefix/experiment/run/tasks/0001/488/green.ome.zarr")

    location = describe_image_location(machine, spec, target)

    assert location == ObjectLocation(
        role=LocationRole.DESTINATION,
        host="camera-1",
        store="vast",
        bucket="buffer",
        key="prefix/experiment/run/tasks/0001/488/green.ome.zarr",
    )


_STARTED = dt.datetime(2026, 11, 30, 15, 10, 0, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("text", "values", "folders"),
    [
        (PathTemplate.RUN_FOLDER, {"__instrument__": "scope", "__acquisition__": None}, "scope_20261130-151000"),
        (
            PathTemplate.RUN_FOLDER,
            {"__instrument__": "scope", "__acquisition__": "beads test"},
            "scope_20261130-151000_beads-test",
        ),
        ("id_{subject}_{__start_time__:%Y-%m-%d}", {"subject": "684 810/A"}, "id_684-810-A_2026-11-30"),
        ("{project}/{__task__}/{chamber.medium}", {"__task__": "spots", "chamber": {"medium": "water"}}, "spots/water"),
        ("{__start_time__:%H:%M}", {}, "15-10"),
    ],
)
def test_a_template_fills_in_safe_values_drops_an_empty_value_with_its_separator_and_an_empty_level(
    text: str, values: dict[str, object], folders: str
) -> None:
    assert PathTemplate(text).fill({"__start_time__": _STARTED, **values}) == PurePosixPath(folders)


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("{x!r}", "no conversion"),
        ("{__start_time__:%-d}", "differ by platform"),
        ("{x:%Y}", "only {__start_time__} takes a format"),
        ("a//b", "names no folder"),
        ("../{x}", "names no folder"),
        ("{a[0]}", "is not a name"),
        ("{x", "is not a template"),
    ],
)
def test_text_that_is_not_a_template_is_refused(text: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        PathTemplate(text)


def test_a_placeholder_shows_as_written_in_place_of_its_value() -> None:
    template = PathTemplate("run_{__start_time__:%Y}/x")

    assert template.fill({}, {"__start_time__": "{start time}"}) == PurePosixPath("run_{start time}/x")


def _sizing(host: str, disk: str | None, raw: int, needed: int, free: int) -> CameraSizing:
    return CameraSizing(
        raw_bytes=raw,
        needed_bytes=needed,
        buffer_bytes=1,
        min_buffers=2,
        ram_budget_bytes=2,
        host=host,
        disk=disk,
        free_bytes=free,
    )


def test_cameras_that_write_to_1_disk_of_1_computer_add_up() -> None:
    sizings = {
        "cam_1": _sizing("a", "/data", raw=600, needed=600, free=1000),
        "cam_2": _sizing("a", "/data", raw=500, needed=500, free=1000),
        "cam_3": _sizing("b", "/data", raw=600, needed=600, free=1000),
    }

    spaces = StorageSpace.of(sizings)

    assert [(s.host, s.cameras, s.raw_bytes, s.needed_bytes, s.fits) for s in spaces] == [
        ("a", ["cam_1", "cam_2"], 1100, 1100, False),
        ("b", ["cam_3"], 600, 600, True),
    ]


def test_a_disk_of_unknown_free_space_always_fits() -> None:
    (space,) = StorageSpace.of({"cam_1": _sizing("a", None, raw=10**15, needed=0, free=-1)})
    assert space.fits
    assert space.raw_bytes == 10**15
