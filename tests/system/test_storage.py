import datetime
from pathlib import PurePosixPath

import pytest
from cloudpathlib import S3Path
from ome_zarr_writer import DirectS3, Local, StagedS3
from vxlib.s3 import S3Store

from vxl.devices.camera.base import CameraSizing
from vxl.storage import (
    LocalLocation,
    LocationRole,
    ObjectLocation,
    PathTemplate,
    RemoteTarget,
    StorageSpace,
    StorageSpec,
)
from vxl.system import Remote, System


def test_resolve_local_storage(tmp_path) -> None:
    system = System(store=tmp_path / "store", scratch=tmp_path / "scratch", remotes={})
    spec = StorageSpec()

    resolved = system.resolve_storage(spec, PurePosixPath("experiment/run/tile/profile/channel"))

    assert isinstance(resolved, Local)
    assert resolved.target == tmp_path / "store/experiment/run/tile/profile/channel"


def _registry(tmp_path) -> System:
    """Construct a System whose registry holds one remote with a non-empty ``roots`` catalog."""
    remote = Remote(
        connection=S3Store(endpoint="http://10.128.113.13", region="aind"),
        roots={"Test Dir": "buffer/prefix"},
    )
    return System(store=tmp_path / "store", scratch=tmp_path / "scratch", remotes={"vast": remote})


def test_resolve_direct_object_storage_hands_over_the_bare_connection(tmp_path) -> None:
    """The writer hashes the store to cache its S3 client per connection, and a `Remote`'s ``roots``
    dict is unhashable -- so resolution must pass `Remote.connection`, never the `Remote` itself."""
    system = _registry(tmp_path)
    spec = StorageSpec(
        remote=RemoteTarget(store="vast", root="buffer/prefix"),
    )

    resolved = system.resolve_storage(spec, PurePosixPath("experiment/run/tile/488"))

    assert isinstance(resolved, DirectS3)
    assert type(resolved.store) is S3Store
    assert hash(resolved.store) == hash(system.remotes["vast"].connection)
    assert str(resolved.target) == "s3://buffer/prefix/experiment/run/tile/488"


def test_resolve_staged_object_storage_hands_over_the_bare_connection(tmp_path) -> None:
    system = _registry(tmp_path)
    spec = StorageSpec(
        remote=RemoteTarget(store="vast", root="buffer/prefix", stage=True),
    )

    resolved = system.resolve_storage(spec, PurePosixPath("experiment/run/tile/488"))

    assert isinstance(resolved, StagedS3)
    assert type(resolved.store) is S3Store
    assert resolved.scratch == tmp_path / "scratch/experiment/run/tile/488"


def test_describe_local_dataset_location(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(System, "hostname", staticmethod(lambda: "camera-1"))
    system = System(store=tmp_path / "store", scratch=tmp_path / "scratch", remotes={})
    spec = StorageSpec()
    target = tmp_path / "experiment/run/tasks/0001/488/green.ome.zarr"

    location = system.describe_image_location(spec, target)

    assert location == LocalLocation(
        role=LocationRole.DESTINATION,
        host="camera-1",
        path=str(target),
    )


def test_describe_staged_object_dataset_location_uses_destination(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(System, "hostname", staticmethod(lambda: "camera-1"))
    system = System(store=tmp_path / "store", scratch=tmp_path / "scratch", remotes={})
    spec = StorageSpec(
        remote=RemoteTarget(store="vast", root="buffer/prefix", stage=True),
    )
    target = S3Path("s3://buffer/prefix/experiment/run/tasks/0001/488/green.ome.zarr")

    location = system.describe_image_location(spec, target)

    assert location == ObjectLocation(
        role=LocationRole.DESTINATION,
        host="camera-1",
        store="vast",
        bucket="buffer",
        key="prefix/experiment/run/tasks/0001/488/green.ome.zarr",
    )


_STARTED = datetime.datetime(2026, 11, 30, 15, 10, 0, tzinfo=datetime.UTC)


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
