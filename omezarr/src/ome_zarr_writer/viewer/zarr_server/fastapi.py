"""Serve local Zarr datasets to Neuroglancer through FastAPI."""

import logging
import threading
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .base import ZarrServer, get_host_ip

log = logging.getLogger(__name__)


class FastAPIZarrServer(ZarrServer):
    """Mount dataset parent directories on the supplied application, or create an application for the viewer."""

    def __init__(
        self,
        host: str = "0.0.0.0",  # noqa: S104 - serves remote viewers
        port: int = 9000,
        app: FastAPI | None = None,
    ):
        self.host = host
        self._port = port
        self.app = app if app is not None else FastAPI()
        self.server_thread: threading.Thread | None = None
        self._cors_added = False
        self._mounted_paths: dict[str, Path] = {}

    @property
    def port(self) -> int:
        return self._port

    def _ensure_cors(self):
        if not self._cors_added:
            self.app.add_middleware(
                CORSMiddleware,
                allow_origins=["*"],
                allow_methods=["*"],
                allow_headers=["*"],
                expose_headers=["Content-Range", "Content-Length", "Accept-Ranges"],
            )
            self._cors_added = True

    def get_url_for_zarr(self, zarr_path: Path, use_localhost: bool = True) -> str:
        zarr_path = zarr_path.expanduser().resolve()
        parent_dir = zarr_path.parent
        mount_name = parent_dir.name

        if mount_name not in self._mounted_paths:
            self.app.mount(
                f"/{mount_name}", StaticFiles(directory=str(parent_dir), html=False), name=f"zarr_{mount_name}"
            )
            self._mounted_paths[mount_name] = parent_dir
            log.info("mounted %s → /%s/", parent_dir, mount_name)

        host = "localhost" if use_localhost else get_host_ip()
        url = f"http://{host}:{self._port}/{mount_name}/{zarr_path.name}/"
        log.info("zarr URL: %s", url)
        return url

    def start(self) -> None:
        """Start the FastAPI server in a background thread."""
        if self.server_thread is not None:
            log.warning("server already running")
            return

        self._ensure_cors()

        def run_server():
            uvicorn.run(self.app, host=self.host, port=self._port, log_level="info")

        self.server_thread = threading.Thread(target=run_server, daemon=True)
        self.server_thread.start()
        log.info("FastAPI server started on %s:%d", self.host, self._port)

    def stop(self) -> None:
        """Drop the thread handle. The server started by this wrapper continues to run in its daemon thread."""
        if self.server_thread:
            log.info("server running in background thread, will stop when main program exits")
            self.server_thread = None
