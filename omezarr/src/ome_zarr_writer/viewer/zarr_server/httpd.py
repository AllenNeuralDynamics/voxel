"""Serve local datasets with byte-range reads for sharded Zarr arrays."""

import logging
import os
import threading
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from typing import ClassVar
from urllib.parse import unquote

from .base import ZarrServer, get_host_ip

log = logging.getLogger(__name__)


class CORSRequestHandler(SimpleHTTPRequestHandler):
    """
    HTTP request handler with CORS support and proper range request handling.

    This handler fixes issues with Zarr v3 range requests by:
    1. Properly setting CORS headers (including Content-Range, Accept-Ranges)
    2. Using SimpleHTTPRequestHandler's built-in range request support
    3. Serving files from multiple root directories
    """

    mount_points: ClassVar[dict[str, Path]] = {}

    def end_headers(self):
        """Add CORS headers before ending headers."""
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        # Critical for range requests
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges")
        super().end_headers()

    def do_OPTIONS(self):
        """Handle preflight CORS requests."""
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        """Handle GET requests with support for multiple mount points."""
        path = unquote(self.path)

        if "?" in path:
            path = path.split("?")[0]

        for mount_name, root_dir in self.mount_points.items():
            if path.startswith(f"/{mount_name}/"):
                relative_path = path[len(f"/{mount_name}/") :]

                file_path = root_dir / relative_path

                # Security check - ensure path is within root_dir
                try:
                    file_path = file_path.resolve()
                    resolved_root = root_dir.resolve()
                    if not str(file_path).startswith(str(resolved_root)):
                        self.send_error(403, "Access denied")
                        return
                except (ValueError, OSError):
                    self.send_error(404, "File not found")
                    return

                self._serve_file(file_path)
                return

        self.send_error(404, f"Mount point not found for path: {path}")

    def do_HEAD(self):
        """Handle HEAD requests (required for range request negotiation)."""
        path = unquote(self.path)

        if "?" in path:
            path = path.split("?")[0]

        for mount_name, root_dir in self.mount_points.items():
            if path.startswith(f"/{mount_name}/"):
                relative_path = path[len(f"/{mount_name}/") :]
                file_path = root_dir / relative_path

                try:
                    file_path = file_path.resolve()
                    resolved_root = root_dir.resolve()
                    if not str(file_path).startswith(str(resolved_root)):
                        self.send_error(403, "Access denied")
                        return
                except (ValueError, OSError):
                    self.send_error(404, "File not found")
                    return

                self._send_head(file_path)
                return

        self.send_error(404, f"Mount point not found for path: {path}")

    def _send_head(self, file_path: Path):
        try:
            f = file_path.open("rb")
        except OSError:
            self.send_error(404, "File not found")
            return

        try:
            fs = os.fstat(f.fileno())
            self.send_response(200)
            self.send_header("Content-type", self.guess_type(str(file_path)))
            self.send_header("Content-Length", str(fs[6]))
            self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
        finally:
            f.close()

    def _serve_file(self, file_path: Path):
        try:
            f = file_path.open("rb")
        except OSError:
            self.send_error(404, "File not found")
            return

        try:
            fs = os.fstat(f.fileno())
            file_size = fs[6]

            range_header = self.headers.get("Range")
            if range_header:
                try:
                    byte_range = range_header.replace("bytes=", "").split("-")
                    start = int(byte_range[0]) if byte_range[0] else 0
                    end = int(byte_range[1]) if len(byte_range) > 1 and byte_range[1] else file_size - 1

                    if start >= file_size or end >= file_size or start > end:
                        self.send_error(416, "Requested Range Not Satisfiable")
                        return

                    self.send_response(206)
                    self.send_header("Content-type", self.guess_type(str(file_path)))
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                    self.send_header("Content-Length", str(end - start + 1))
                    self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()

                    f.seek(start)
                    bytes_to_send = end - start + 1
                    self.wfile.write(f.read(bytes_to_send))
                except (ValueError, IndexError):
                    self.send_error(400, "Bad Range Header")
                    return
            else:
                self.send_response(200)
                self.send_header("Content-type", self.guess_type(str(file_path)))
                self.send_header("Content-Length", str(file_size))
                self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

                self.wfile.write(f.read())
        finally:
            f.close()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib override parameter name
        """Log HTTP requests for debugging."""
        msg = format % args
        # Suppress 404 errors for chunk files (common for Zarr chunk probing)
        # Chunk paths typically end with /c/numbers like /c/0/1/3
        if "404" in msg and "/c/" in msg:
            return
        if "200" in msg or "206" in msg:
            log.debug("%s - %s", self.address_string(), msg)
        elif "404" in msg:
            log.warning("%s - %s", self.address_string(), msg)
        else:
            log.info("%s - %s", self.address_string(), msg)


class HTTPDZarrServer(ZarrServer):
    """Manages HTTP server in a separate thread with mount points."""

    def __init__(
        self,
        host: str = "0.0.0.0",  # noqa: S104 - serves remote viewers
        port: int = 9000,
    ):
        self.host = host
        self._port = port
        self.server: HTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.mount_points: dict[str, Path] = {}

    @property
    def port(self) -> int:
        return self._port

    def add_mount_point(self, mount_name: str, directory: Path) -> None:
        directory = directory.expanduser().resolve()
        self.mount_points[mount_name] = directory
        CORSRequestHandler.mount_points = self.mount_points
        log.info("mounted %s → /%s/", directory, mount_name)

    def get_url_for_zarr(self, zarr_path: Path, use_localhost: bool = True) -> str:
        zarr_path = zarr_path.expanduser().resolve()
        parent_dir = zarr_path.parent
        mount_name = parent_dir.name

        if mount_name not in self.mount_points:
            self.add_mount_point(mount_name, parent_dir)

        host = "localhost" if use_localhost else get_host_ip()
        url = f"http://{host}:{self.port}/{mount_name}/{zarr_path.name}/"
        log.info("zarr URL: %s", url)
        return url

    def start(self) -> None:
        """Start the HTTP server in a background thread."""
        if self.server is not None:
            log.warning("server already running")
            return

        self.server = HTTPServer((self.host, self.port), CORSRequestHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        log.info("HTTP server started on %s:%d", self.host, self.port)

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server = None
        if self.thread:
            self.thread.join(timeout=5)
            self.thread = None
