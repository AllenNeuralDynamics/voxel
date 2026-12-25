"""Build web/app into vxl_app.server's static folder before packaging Voxel."""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


def _run(command: list[str], *, cwd: Path) -> None:
    executable = shutil.which(command[0])
    if executable is None:
        raise SystemExit(f"Required build command is not installed: {command[0]}")
    result = subprocess.run([executable, *command[1:]], cwd=cwd, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)


def main() -> None:
    _run(["vp", "install", "--frozen-lockfile"], cwd=WEB)
    _run(["vp", "run", "build"], cwd=WEB / "app")
    args = sys.argv[1:]
    if not any(arg in {"--package", "--all-packages"} or arg.startswith("--package=") for arg in args):
        args.insert(0, "--all-packages")
    _run(["uv", "build", *args], cwd=ROOT)


if __name__ == "__main__":
    main()
