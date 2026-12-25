import pkgutil
import subprocess
import sys

import vxlib


def test_every_module_except_calibration_imports_without_numpy() -> None:
    names = [
        module.name for module in pkgutil.walk_packages(vxlib.__path__, "vxlib.") if module.name != "vxlib.calibration"
    ]
    code = "import sys\nsys.modules['numpy'] = None\n" + "\n".join(f"import {name}" for name in names)
    subprocess.run([sys.executable, "-c", code], check=True)
