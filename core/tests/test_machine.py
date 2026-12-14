"""The registry of the Voxel processes on one machine, and the RAM budget they share through it."""

import sqlite3
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from typing import NamedTuple

import pytest
from vxl_core.machine import Machine, MachineSettings

_GIB = 1024**3
_OTHER_PROCESS = """
import sys
from vxl_core.machine import MachineSettings
from vxl_core.machine import Machine

machine = Machine(MachineSettings(max_ram_fraction=0.5))
machine.registry.join("other")
budget = machine.ram
budget.reserve("cam_b", weight=float(sys.argv[1]))
print("ready", machine.registry.pid, flush=True)
if sys.stdin.readline().strip() == "release":
    budget.release("cam_b")
    print("released", flush=True)
    sys.stdin.readline()
"""


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Machine:
    """A machine with its own home, 8 GiB of available RAM, and half of it as its budget."""
    monkeypatch.setenv("VOXEL_HOME", str(tmp_path))
    monkeypatch.setattr(Machine, "available_ram_bytes", staticmethod(lambda: 8 * _GIB))
    return Machine(MachineSettings(max_ram_fraction=0.5))


class _Other(NamedTuple):
    """The other process, and the pid it gives: on Windows ``process.pid`` is the venv's launcher, and the
    interpreter that joins the registry is a child of it."""

    process: subprocess.Popen[str]
    pid: int


@pytest.fixture
def other(machine: Machine) -> Generator[_Other]:
    """Another process on the machine that has joined the registry and reserved RAM for ``cam_b`` with weight 1."""
    del machine  # the other process inherits its home
    process = subprocess.Popen(
        [sys.executable, "-c", _OTHER_PROCESS, "1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    ready, pid = process.stdout.readline().split()
    assert ready == "ready"
    yield _Other(process, int(pid))
    process.kill()
    process.wait()


def test_one_process_gets_the_whole_budget(machine: Machine) -> None:
    assert machine.ram_budget_bytes == 4 * _GIB
    assert machine.ram.reserve("cam_a") == 4 * _GIB


def test_consumers_in_one_process_share_by_weight(machine: Machine) -> None:
    budget = machine.ram
    budget.reserve("cam_a", weight=1)
    budget.reserve("cam_b", weight=3)

    assert (budget.reserved("cam_a"), budget.reserved("cam_b")) == (1 * _GIB, 3 * _GIB)


@pytest.mark.slow
def test_two_processes_share_the_budget_and_the_registry_lists_each_with_its_claims(
    machine: Machine, other: _Other
) -> None:
    machine.registry.join("station")

    reserved = machine.ram.reserve("cam_a")

    listed = {entry.name: (entry.pid, entry.claims) for entry in machine.registry.processes()}
    assert reserved == 2 * _GIB
    assert listed == {
        "station": (machine.registry.pid, {"ram": {"cam_a": 1.0}}),
        "other": (other.pid, {"ram": {"cam_b": 1.0}}),
    }


@pytest.mark.slow
def test_a_release_in_another_process_gives_its_share_back(machine: Machine, other: _Other) -> None:
    budget = machine.ram
    budget.reserve("cam_a")
    assert other.process.stdin is not None
    assert other.process.stdout is not None

    other.process.stdin.write("release\n")
    other.process.stdin.flush()
    assert other.process.stdout.readline().strip() == "released"

    assert budget.reserved("cam_a") == 4 * _GIB


@pytest.mark.slow
def test_a_process_that_dies_loses_its_claims(machine: Machine, other: _Other) -> None:
    budget = machine.ram
    assert budget.reserve("cam_a") == 2 * _GIB

    other.process.kill()
    other.process.wait()

    assert budget.reserved("cam_a") == 4 * _GIB
    assert [entry.pid for entry in machine.registry.processes()] == [machine.registry.pid]


def test_a_process_that_leaves_takes_its_claims_with_it(machine: Machine) -> None:
    machine.registry.claim("ram", "cam_a", 1.0)

    machine.registry.leave()

    assert machine.registry.claims("ram") == {}
    assert machine.registry.processes() == []


def test_an_unknown_consumer_is_refused(machine: Machine) -> None:
    with pytest.raises(KeyError, match="cam_x"):
        machine.ram.reserved("cam_x")
    with pytest.raises(ValueError, match="weight"):
        machine.ram.reserve("cam_a", weight=0)


def test_a_file_of_another_version_is_rebuilt_and_live_claims_come_back(machine: Machine) -> None:
    budget = machine.ram
    budget.reserve("cam_a")
    path = machine.dir / "processes.sqlite3"
    old = sqlite3.connect(path)
    old.execute("DROP TABLE claims")
    old.execute("PRAGMA user_version = 0")
    old.commit()
    old.close()

    assert budget.reserved("cam_a") == 4 * _GIB
    assert machine.registry.claims("ram") == {(machine.registry.pid, "cam_a"): 1.0}
