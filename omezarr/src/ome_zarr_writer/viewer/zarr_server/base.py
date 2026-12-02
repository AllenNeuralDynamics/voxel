import socket
from abc import ABC, abstractmethod
from pathlib import Path

_HOST_IP: str = "localhost"
_HOST_NAME: str = socket.gethostname()


def get_host_name() -> str:
    return _HOST_NAME


def get_host_ip() -> str:
    global _HOST_IP  # noqa: PLW0603 - process-local lazy cache

    if _HOST_IP == "localhost":
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            if ip is not None:
                _HOST_IP = ip
        except Exception:
            return _HOST_IP

    return _HOST_IP


class ZarrServer(ABC):
    """Expose local dataset directories to a Neuroglancer viewer over HTTP."""

    @property
    @abstractmethod
    def port(self) -> int: ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def get_url_for_zarr(self, zarr_path: Path, use_localhost: bool = True) -> str:
        """Mount the dataset parent and return a viewer URL. Choose the host IP for a viewer on another machine."""
        ...
