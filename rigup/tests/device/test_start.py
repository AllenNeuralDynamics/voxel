import threading
from collections.abc import Mapping
from typing import Any

import pytest
from rigup.config import DeviceConfig
from rigup.device import Device, DeviceController, start_devices
from rigup.interface import StreamTier, action
from vxlib.issues import describe_chain


class Hub(Device, kind="hub"):
    """Hands out slots, as an Oxxius combiner or an ASI Tiger does, and says where each call ran."""

    def __init__(self, device_id: str) -> None:
        super().__init__(device_id)
        self.built_on = threading.current_thread().name
        self.reserved: list[tuple[str, str]] = []

    def reserve(self, owner: str) -> None:
        self.reserved.append((owner, threading.current_thread().name))

    @action(desc="Say which thread runs this")
    def where(self) -> str:
        return threading.current_thread().name


class Slot(Device, kind="slot"):
    """Claims its slot on the hub while it is built."""

    def __init__(self, device_id: str, hub: Hub) -> None:
        super().__init__(device_id)
        hub.reserve(device_id)


fragile: list["Fragile"] = []


class Fragile(Device, kind="fragile"):
    """Opens a resource it must give back, and has a setting that a config cannot set."""

    def __init__(self, device_id: str) -> None:
        super().__init__(device_id)
        self.disposed_on: str | None = None
        fragile.append(self)

    @property
    def locked(self) -> bool:
        return True

    def dispose(self) -> None:
        self.disposed_on = threading.current_thread().name


class Refusing(DeviceController["Unstartable"]):
    def __init__(self, device: "Unstartable", *, streaming: Mapping[StreamTier, float] | None = None) -> None:
        super().__init__(device, streaming=streaming)
        raise RuntimeError("this controller cannot start")


class Unstartable(Fragile, kind="unstartable", controller=Refusing):
    pass


def config(cls: str, **init: object) -> DeviceConfig:
    return DeviceConfig(target=f"{__name__}.{cls}", init=init)


def device_threads() -> set[str]:
    return {thread.name for thread in threading.enumerate() if thread.name.startswith("device-")}


async def close(controllers: dict[str, DeviceController[Any]]) -> None:
    for controller in reversed(controllers.values()):
        await controller.close()


async def test_a_device_is_set_up_on_the_thread_that_runs_it() -> None:
    controllers, errors = await start_devices({"hub": config("Hub")})
    try:
        assert errors == {}
        assert controllers["hub"].device.built_on == "device-hub"
        assert (await controllers["hub"].execute("where")).unwrap() == "device-hub"
    finally:
        await close(controllers)


async def test_a_constructor_reaches_a_dependency_built_beside_it() -> None:
    controllers, errors = await start_devices({"hub": config("Hub"), "slot": config("Slot", hub="hub")})
    try:
        assert errors == {}
        assert controllers["hub"].device.reserved == [("slot", "device-hub")]
    finally:
        await close(controllers)


async def test_a_constructor_reaches_a_dependency_that_is_already_started() -> None:
    """The shell opens devices 1 at a time: the hub has its controller before the slot is built."""
    first, _ = await start_devices({"hub": config("Hub")})
    hub = first["hub"].device
    second, errors = await start_devices({"slot": config("Slot", hub="hub")}, ready={"hub": hub})
    try:
        assert errors == {}
        assert hub.reserved == [("slot", "device-hub")]
    finally:
        await close(second)
        await close(first)


async def test_a_failed_default_disposes_the_device_on_its_thread() -> None:
    fragile.clear()
    before = device_threads()
    configs = {"dev": DeviceConfig(target=f"{__name__}.Fragile", defaults={"locked": False})}

    controllers, errors = await start_devices(configs)

    assert controllers == {}
    assert errors["dev"].code == "build.defaults"
    assert fragile[0].disposed_on == "device-dev"
    assert device_threads() == before


async def test_a_device_whose_controller_cannot_start_is_disposed() -> None:
    fragile.clear()
    before = device_threads()

    controllers, errors = await start_devices({"dev": config("Unstartable")})

    assert controllers == {}
    assert "cannot start" in describe_chain(errors["dev"].cause)
    assert fragile[0].disposed_on == "device-dev"
    assert device_threads() == before


async def test_a_started_device_takes_1_controller() -> None:
    controllers, _ = await start_devices({"hub": config("Hub")})
    try:
        with pytest.raises(TypeError, match="already taken"):
            controllers["hub"].device.make_controller()
    finally:
        await close(controllers)
