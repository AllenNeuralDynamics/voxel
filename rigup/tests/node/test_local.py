import logging
import threading
from collections.abc import AsyncIterator

import pytest
from pydantic import ValidationError
from rigup.config import DeviceConfig
from rigup.node import LocalNode
from rigup_fakes import MockHolder, MockPart, Probe, Unreadable
from vxlib.issues import describe_chain

MOCK = "rigup_fakes.MockDevice"
PROBE = {"p": DeviceConfig(target="rigup_fakes.Probe")}


def device_threads() -> list[str]:
    return [thread.name for thread in threading.enumerate() if thread.name.startswith("device-")]


def probe_of(node: LocalNode) -> Probe:
    device = node.devices["p"].adapter.device
    assert isinstance(device, Probe)
    return device


@pytest.fixture
async def node() -> AsyncIterator[LocalNode]:
    node = LocalNode(node_id="test-local")
    yield node
    for handle in node.devices.values():
        device = handle.adapter.device
        if isinstance(device, Probe):
            device.release.set()
    await node.close()


async def test_build_returns_a_handle_per_device(node: LocalNode) -> None:
    configs = {"dev_a": DeviceConfig(target=MOCK), "dev_b": DeviceConfig(target=MOCK)}

    handles, errors = await node.build_devices(configs)

    assert errors == {}
    assert set(handles) == set(node.devices) == {"dev_a", "dev_b"}


async def test_build_replaces_the_previous_devices(node: LocalNode) -> None:
    await node.build_devices({"dev_1": DeviceConfig(target=MOCK)})

    await node.build_devices({"dev_2": DeviceConfig(target=MOCK)})

    assert set(node.devices) == {"dev_2"}


async def test_build_gives_a_device_the_part_itself(node: LocalNode) -> None:
    glass = MockPart(id="glass", value=1.5)
    configs = {"holder": DeviceConfig(target="rigup_fakes.MockHolder", init={"held": "glass"})}

    handles, errors = await node.build_devices(configs, {"glass": glass})

    assert errors == {}
    holder = handles["holder"].adapter.device
    assert isinstance(holder, MockHolder)
    assert holder.held is glass


async def test_build_refuses_a_part_listed_as_a_device(node: LocalNode) -> None:
    handles, errors = await node.build_devices({"glass": DeviceConfig(target="rigup_fakes.MockPart")})

    assert handles == {}
    assert errors["glass"].code == "build.import"
    assert "not a subclass of Device" in describe_chain(errors["glass"].cause)


async def test_rebuilding_keeps_one_device_thread(node: LocalNode) -> None:
    before = device_threads()

    for _ in range(50):
        await node.build_devices(PROBE)

    assert device_threads() == [*before, "device-p"]


async def test_a_device_config_streaming_reaches_its_controller(node: LocalNode) -> None:
    handles, _ = await node.build_devices({"fast_one": DeviceConfig(target=MOCK, streaming={"fast": 0.01})})

    interface = await handles["fast_one"].interface()

    assert interface.streaming == {"fast": 0.01, "normal": 1.0, "slow": 10.0}


@pytest.mark.parametrize("streaming", [{"often": 0.1}, {"slow": -1.0}], ids=["unknown-tier", "negative"])
def test_a_device_config_refuses_bad_streaming(streaming: dict[str, float]) -> None:
    with pytest.raises(ValidationError, match="streaming"):
        DeviceConfig.model_validate({"target": MOCK, "streaming": streaming})


async def test_a_command_returns_its_value(node: LocalNode) -> None:
    handles, _ = await node.build_devices({"dev": DeviceConfig(target=MOCK)})

    result = await handles["dev"].call("set_value", v=42.0)

    assert result == 42.0


async def test_a_set_property_reads_back(node: LocalNode) -> None:
    handles, _ = await node.build_devices({"dev": DeviceConfig(target=MOCK, init={"initial_value": 1.0})})
    await handles["dev"].props.set(value=99.0)

    props = await handles["dev"].props.get("value")

    assert props["value"].unwrap().value == 99.0


async def test_unknown_or_read_only_properties_are_refused(node: LocalNode) -> None:
    handles, _ = await node.build_devices({"dev": DeviceConfig(target=MOCK)})

    written = await handles["dev"].props.set(no_such_property=1, enabled=True)

    assert not written["no_such_property"].is_ok
    assert not written["enabled"].is_ok
    assert not (await handles["dev"].props.get("no_such_property"))["no_such_property"].is_ok


async def test_a_device_log_reaches_handlers_from_the_device_thread(
    node: LocalNode, caplog: pytest.LogCaptureFixture
) -> None:
    handles, _ = await node.build_devices(PROBE)
    caplog.clear()

    with caplog.at_level(logging.INFO):
        await handles["p"].execute("log_it")

    assert [(r.getMessage(), r.threadName) for r in caplog.records] == [("hello-from-device", "device-p")]


async def test_close_all_devices_closes_a_holder_before_what_it_holds(node: LocalNode) -> None:
    configs = {
        "p": DeviceConfig(target="rigup_fakes.Probe"),
        "holder": DeviceConfig(target="rigup_fakes.ClosingHolder", init={"held": "p"}),
    }
    await node.build_devices(configs)
    probe = probe_of(node)

    await node.close_all_devices()

    assert probe.events == ["holder closed", "closed on device-p"]


async def test_close_device_removes_only_that_device(node: LocalNode) -> None:
    await node.build_devices({"dev_a": DeviceConfig(target=MOCK), "dev_b": DeviceConfig(target=MOCK)})

    await node.close_device("dev_a")

    assert set(node.devices) == {"dev_b"}


async def test_close_device_ignores_an_unknown_id(node: LocalNode) -> None:
    await node.close_device("nonexistent")

    assert node.devices == {}


async def test_close_raises_when_a_device_close_raises(node: LocalNode) -> None:
    await node.build_devices({"p": DeviceConfig(target="rigup_fakes.Probe", init={"close_mode": "raise"})})

    with pytest.raises(ExceptionGroup) as raised:  # 1 error for each device that did not close
        await node.close()

    assert raised.group_contains(RuntimeError, match="close failed")
    assert node.devices == {}


async def test_a_node_builds_again_after_a_device_close_raised(node: LocalNode) -> None:
    await node.build_devices({"p": DeviceConfig(target="rigup_fakes.Probe", init={"close_mode": "raise"})})
    with pytest.raises(ExceptionGroup):
        await node.close()

    handles, errors = await node.build_devices(PROBE)

    assert errors == {}
    assert (await handles["p"].execute("bump", times=1)).unwrap() == 1


async def test_a_handle_refuses_calls_after_its_node_closed() -> None:
    node = LocalNode()
    handles, _ = await node.build_devices(PROBE)
    await node.close()

    result = await handles["p"].execute("peak")

    assert not result


async def test_a_new_handle_has_a_value_for_each_property(node: LocalNode) -> None:
    handles, _ = await node.build_devices({"dev": DeviceConfig(target=MOCK, init={"initial_value": 3.0})})

    cache = handles["dev"].props.cache

    assert {name: model.value for name, model in cache.items()} == {"value": 3.0, "enabled": False}


async def test_a_device_with_a_property_it_cannot_read_fails_to_build_and_is_closed(node: LocalNode) -> None:
    configs = {"dev": DeviceConfig(target=MOCK), "bad": DeviceConfig(target="rigup_fakes.Unreadable")}

    handles, errors = await node.build_devices(configs)

    assert set(handles) == set(node.devices) == {"dev"}
    bad = errors["bad"]
    assert (bad.code, bad.msg, describe_chain(bad.cause)) == (
        "build.properties",
        "Unable to read 'serial'.",
        "RuntimeError: no answer",
    )
    assert Unreadable.disposed
