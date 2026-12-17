"""SeqSweep hardware runtime: opens the rig and checks the built devices against the config."""

import asyncio
import logging
from collections.abc import Mapping

from rigup.device import DeviceHandle, DeviceInterface
from rigup.rig import Rig
from vxlib.issues import Problems

from seqsweep.config import SeqSweepConfig
from seqsweep.devices.scan_controller.handle import ScanControllerHandle
from seqsweep.devices.z_stage.handle import ZStageHandle
from vxl.station.errors import StartupError

from .codes import HalIssueCode

logger = logging.getLogger(__name__)


class HAL:
    """Runtime hardware abstraction: opens the rig and exposes devices by type."""

    def __init__(self, config: SeqSweepConfig, name: str = "SeqSweepHAL") -> None:
        self._config = config
        self._rig = Rig(config, name)

        self.scan_controllers: dict[str, ScanControllerHandle] = {}
        self.z_stages: dict[str, ZStageHandle] = {}
        self._device_interfaces: dict[str, DeviceInterface] = {}

    @property
    def config(self) -> SeqSweepConfig:
        return self._config

    @property
    def rig(self) -> Rig:
        return self._rig

    @property
    def devices(self) -> dict[str, DeviceHandle]:
        return self.rig.devices

    @property
    def device_interfaces(self) -> Mapping[str, DeviceInterface]:
        """Interfaces retained from the successful startup inspection."""
        return dict(self._device_interfaces)

    @property
    def scan_controller(self) -> ScanControllerHandle:
        if (handle := self.scan_controllers.get(self._config.scan_controller)) is None:
            raise RuntimeError("HAL is not open — scan controller is unavailable")
        return handle

    @property
    def z_stage(self) -> ZStageHandle:
        if (handle := self.z_stages.get(self._config.z_stage)) is None:
            raise RuntimeError("HAL is not open — Z stage is unavailable")
        return handle

    async def open(self) -> None:
        try:
            await self._rig.open()
            problems = Problems(self.rig.build_errors.values())
            inspected, interface_unavailable = await self._inspect_and_classify_devices()
            problems += inspected
            unavailable = set(self.rig.build_errors) | interface_unavailable
            problems += self._compatibility_problems(unavailable)
        except BaseException:
            await self.close()
            raise
        if errors := problems.errors():
            await self.close()
            raise StartupError(errors.as_fatal())

    async def close(self) -> None:
        self._device_interfaces = {}
        self.scan_controllers.clear()
        self.z_stages.clear()
        await self._rig.close()

    async def _inspect_and_classify_devices(self) -> tuple[Problems, set[str]]:
        """Inspect and classify every built device, collecting independent interface failures."""
        devices = list(self.rig.devices.items())
        interfaces = await asyncio.gather(
            *(handle.interface() for _, handle in devices),
            return_exceptions=True,
        )
        problems = Problems()
        unavailable = set()
        for (uid, handle), interface in zip(devices, interfaces, strict=True):
            if isinstance(interface, BaseException):
                if not isinstance(interface, Exception):
                    raise interface
                unavailable.add(uid)
                problems.add(
                    HalIssueCode.DEVICE_INTERFACE,
                    f"Unable to inspect device '{uid}': {interface}",
                    "hal",
                    "devices",
                    uid,
                )
                continue

            self._device_interfaces[uid] = interface

            match interface.kind:
                case "scan_controller":
                    self.scan_controllers[uid] = ScanControllerHandle.wrap(handle)
                case "z_stage":
                    self.z_stages[uid] = ZStageHandle.wrap(handle)
                case _:
                    logger.debug("Uncategorized device '%s' of kind '%s'", uid, interface.kind)
        return problems, unavailable

    def _compatibility_problems(self, unavailable: set[str]) -> Problems:
        """Return all role conflicts detectable from the built device inventory."""
        problems = Problems()
        problems += self._scan_controller_problems(unavailable)
        problems += self._z_stage_problems(unavailable)
        return problems

    def _scan_controller_problems(self, unavailable: set[str]) -> Problems:
        problems = Problems()
        uid = self._config.scan_controller
        if uid not in self.scan_controllers and uid not in unavailable:
            problems.add(
                HalIssueCode.NOT_SCAN_CONTROLLER,
                f"Scan controller '{uid}' is not a scan_controller device.",
                "hal",
                "scan_controller",
            )
        return problems

    def _z_stage_problems(self, unavailable: set[str]) -> Problems:
        problems = Problems()
        uid = self._config.z_stage
        if uid not in self.z_stages and uid not in unavailable:
            problems.add(
                HalIssueCode.NOT_Z_STAGE,
                f"Z stage '{uid}' is not a z_stage device.",
                "hal",
                "z_stage",
            )
        return problems
