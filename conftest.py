"""Fixtures for every test of the repository."""

import os
from collections.abc import Generator
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def _voxel_home(tmp_path_factory: pytest.TempPathFactory) -> Generator[Path]:
    """Give the test run its own Voxel home and drop the shell's other ``VOXEL_`` settings, so tests never read or
    write the machine they run on. The processes that a test starts inherit it."""
    home = tmp_path_factory.mktemp("voxel-home")
    with pytest.MonkeyPatch.context() as patch:
        for name in [name for name in os.environ if name.startswith("VOXEL_")]:
            patch.delenv(name)
        patch.setenv("VOXEL_HOME", str(home))
        yield home
