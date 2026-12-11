"""The devices of a rig file, opened on demand, plus stopping and closing."""

import asyncio
from collections.abc import Coroutine, Mapping
from pathlib import Path
from typing import Any

from rigup.config import DeviceConfig, RigConfig
from rigup.device import Device, DeviceController, start_devices
from vxlib.issues import Problem

from vxl._utils.files import load_yaml


def load_configs(path: Path) -> dict[str, DeviceConfig]:
    """Collect device declarations from the rig and all its nodes. The shell opens selected devices locally."""
    data = load_yaml(path) or {}
    rig = RigConfig.model_validate({key: data[key] for key in ("devices", "nodes") if key in data})
    configs = rig.all_devices
    if not configs:
        raise ValueError(f"No devices found in {path}")
    return configs


class Session:
    """Open devices on demand in the shell process and reuse their dependencies across commands."""

    def __init__(self, configs: dict[str, DeviceConfig]) -> None:
        self.configs = configs
        self.devices: dict[str, Device] = {}
        self.controllers: dict[str, DeviceController[Any]] = {}
        self._runner = asyncio.Runner()

    def run[R](self, call: Coroutine[Any, Any, R]) -> R:
        return self._runner.run(call)

    def open(self, device_id: str) -> tuple[list[str], dict[str, Problem]]:
        """Build a device and its unopened dependencies, each on its own thread, and start them. A constructor can
        call an open dependency, as a laser reserves its slot on a hub."""
        controllers, errors = self.run(start_devices(self._pending(device_id), ready=self.devices))
        self.controllers.update(controllers)
        self.devices.update({name: controller.device for name, controller in controllers.items()})
        return list(controllers), errors

    def close(self) -> dict[str, Exception]:
        """Close dependents before their dependencies and return failures by UID."""
        errors: dict[str, Exception] = {}
        for device_id, controller in reversed(self.controllers.items()):
            try:
                self.run(controller.close())
            except Exception as error:
                errors[device_id] = error
        self._runner.close()
        return errors

    def _pending(self, device_id: str) -> dict[str, DeviceConfig]:
        pending: dict[str, DeviceConfig] = {}

        def visit(name: str) -> None:
            if name in pending or name in self.devices:
                return
            if name not in self.configs:
                raise ValueError(f"Unknown device {name!r}")
            pending[name] = self.configs[name]
            for dependency in _references(self.configs[name].init, self.configs):
                visit(dependency)

        visit(device_id)
        return pending


async def stop(controller: DeviceController[Any]) -> bool:
    """Attempt every declared failsafe and report operation errors together. Return False when none are declared."""
    names = [name for name, info in controller.interface.operations.items() if info.intent == "failsafe"]
    errors = [error for name in names if (error := (await controller.execute(name)).error) is not None]
    if errors:
        raise RuntimeError("; ".join(errors))
    return bool(names)


def _references(value: Any, configs: Mapping[str, DeviceConfig]) -> set[str]:
    if isinstance(value, list):
        items = value
    elif isinstance(value, dict):
        items = value.values()
    else:
        return {value} if isinstance(value, str) and value in configs else set()
    return {dev_id for item in items for dev_id in _references(item, configs)}
