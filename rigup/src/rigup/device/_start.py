"""Build devices on the threads that will run them."""

import traceback
from collections.abc import Mapping
from typing import Any

from vxlib.issues import Problem

from rigup.build import BuildConfig, _build_in_layers, _make, _problem
from rigup.codes import BuildIssueCode
from rigup.config import DeviceConfig

from ._loop import DeviceLoop, owners
from .controller import DeviceController
from .device import Device


async def start_devices(
    configs: Mapping[str, DeviceConfig], ready: Mapping[str, object] | None = None
) -> tuple[dict[str, DeviceController[Any]], dict[str, Problem]]:
    """Build each device on its own thread, in dependency order, and return its controller.

    The constructor and the config's defaults run on the thread the controller then runs the device on. So a
    constructor can call a dependency that is already started, as a laser reserves its slot on an open hub, and a
    vendor SDK is set up on the thread that uses it. ``ready`` holds objects already built, started or not."""
    built, errors = await _build_in_layers(configs, ready, _make_on_own_thread)
    problems = dict(errors)
    controllers: dict[str, DeviceController[Any]] = {}
    for device_id, device in built.items():
        try:
            controllers[device_id] = device.make_controller(streaming=configs[device_id].streaming)
        except Exception as error:
            owners[device].close(device.dispose)
            problems[device_id] = _problem(
                device_id, BuildIssueCode.BUILD_INTERNAL, f"Cannot start {device_id}: {error}", traceback.format_exc()
            )
    return controllers, problems


def _make_on_own_thread(device_id: str, config: BuildConfig, built: Mapping[str, object]) -> Device | Problem:
    loop = DeviceLoop(device_id)
    try:
        made = loop.run_blocking(lambda: _make(device_id, config, built, Device))
    except BaseException:
        loop.close()
        raise
    if isinstance(made, Problem):
        loop.close()
    else:
        owners[made] = loop  # owned from birth: a call from another device's thread hops onto this one
    return made
