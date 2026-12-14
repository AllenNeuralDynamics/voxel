"""The staged upload runs s5cmd again for the whole group when a run fails, after a wait that doubles."""

import subprocess
from pathlib import Path
from typing import Any

import pytest
from cloudpathlib import S3Path
from ome_zarr_writer import transfer
from ome_zarr_writer.transfer import TransferError, TransferJob, run_s5cmd


class _S5cmd:
    """Stands in for ``subprocess.run`` of s5cmd: fails its first ``failures`` runs, then succeeds."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.scripts: list[str] = []

    def __call__(self, args: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.scripts.append(options["input"])
        failed = len(self.scripts) <= self.failures
        error = "write: no buffer space available" if failed else ""
        return subprocess.CompletedProcess(args, 1 if failed else 0, stdout="", stderr=error)


@pytest.fixture
def jobs(tmp_path: Path) -> list[TransferJob]:
    files = [tmp_path / "a", tmp_path / "b"]
    for file in files:
        file.write_bytes(b"12345")
    return [TransferJob(src=file, dest=S3Path(f"s3://bucket/{file.name}")) for file in files]


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(transfer.time, "sleep", slept.append)
    return slept


def _upload(jobs: list[TransferJob]) -> int:
    return run_s5cmd(jobs, None, numworkers=4, retry_count=10, batch_tries=3, batch_wait_s=5.0)


def test_a_failed_run_is_run_again_for_the_whole_group_after_a_wait(
    jobs: list[TransferJob], waits: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    s5cmd = _S5cmd(failures=1)
    monkeypatch.setattr(transfer.subprocess, "run", s5cmd)

    assert _upload(jobs) == 10
    assert waits == [5.0]
    assert len(s5cmd.scripts) == 2
    assert s5cmd.scripts[0] == s5cmd.scripts[1]
    assert s5cmd.scripts[0].count("cp ") == 2


def test_the_last_failed_run_raises_with_its_error_and_the_waits_double(
    jobs: list[TransferJob], waits: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    s5cmd = _S5cmd(failures=3)
    monkeypatch.setattr(transfer.subprocess, "run", s5cmd)

    with pytest.raises(TransferError) as raised:
        _upload(jobs)
    assert str(raised.value) == "Uploading 2 files failed after 3 tries."
    assert raised.value.__notes__ == ["The output of s5cmd:\nwrite: no buffer space available"]
    assert waits == [5.0, 10.0]
    assert len(s5cmd.scripts) == 3
