from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Iterable, Mapping

from vxlib.issues import Problem

from rigup.codes import BuildIssueCode
from rigup.component import Part
from rigup.config import DeviceConfig
from rigup.device._protocol import Err
from rigup.device.handle import DeviceHandle

type DevicesBuildResult = tuple[Mapping[str, DeviceHandle], Mapping[str, Problem]]
type DevicesConfig = Mapping[str, DeviceConfig]


class Node(ABC):
    """A group of devices that are built, used and closed as a unit, wherever they run."""

    @property
    @abstractmethod
    def node_id(self) -> str: ...

    @abstractmethod
    async def open(self) -> None:
        """Make the node ready to build devices."""

    @abstractmethod
    async def close(self) -> None:
        """Close every device and release the node's resources."""

    @abstractmethod
    async def build_devices(
        self, devices: DevicesConfig, parts: Mapping[str, Part] | None = None
    ) -> DevicesBuildResult:
        """Build the devices of this node, replacing any built before.

        A device whose ``init`` names one of ``parts`` gets that part. A device that fails to build is
        reported in the returned problems; the caller decides whether partial success is acceptable.
        """

    @abstractmethod
    async def close_device(self, device_id: str) -> None:
        """Close and remove one device; do nothing if ``id`` is unknown."""

    @abstractmethod
    async def close_all_devices(self) -> None: ...

    @property
    @abstractmethod
    def devices(self) -> dict[str, DeviceHandle]: ...


async def first_read(handle: DeviceHandle) -> Problem | None:
    """Read every property of a newly built device into its handle, so its cache is complete from the start. Return
    a problem if any property cannot be read: its cause is the first property's error, and its detail holds the
    traceback of each on the device's side."""
    code = BuildIssueCode.BUILD_PROPERTIES
    try:
        results = await handle.props.refresh()
    except Exception as error:
        return Problem.from_error(error, code=code, msg="Unable to read the properties.", loc=(handle.id,))
    failed = {name: result.root for name, result in results.results.items() if isinstance(result.root, Err)}
    if not failed:
        return None
    return Problem(
        code=code,
        msg="Unable to read " + ", ".join(f"'{name}'" for name in failed) + ".",
        loc=(handle.id,),
        cause=next(iter(failed.values())).error,
        detail="\n".join(f"'{name}':\n{found.detail}" for name, found in failed.items()),
    )


async def close_each(device_ids: Iterable[str], close: Callable[[str], Awaitable[None]]) -> None:
    """Close every device in ``ids`` in reverse, so a device closes before those it was given, even when one fails;
    then raise the failures as 1 group."""
    errors: list[Exception] = []
    for device_id in reversed(list(device_ids)):
        try:
            await close(device_id)
        except Exception as e:
            e.add_note(f"Closing device {device_id}")
            errors.append(e)
    if errors:
        raise ExceptionGroup("Devices did not close", errors)
