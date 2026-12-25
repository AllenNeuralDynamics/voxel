"""Running ``vxl`` as a person without a terminal would: its own process, a Voxel home of its own, no input."""

import os
import subprocess
import sys
from pathlib import Path


def vxl(home: Path, *args: str, typed: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run ``vxl args`` with ``home`` as its Voxel home and no terminal, so it asks nothing. ``typed``: the lines that
    a shell reads."""
    env = os.environ | {"VOXEL_HOME": str(home)}
    command = [sys.executable, "-m", "vxl_app.cli", *args]
    return subprocess.run(command, env=env, input=typed, capture_output=True, text=True, timeout=120, check=False)
