import logging
import threading
from collections.abc import Callable

_log = logging.getLogger(__name__)


class Poller:
    """Run the callback on a daemon thread, waiting the configured interval after each invocation.
    Callback exceptions are logged and polling continues. Each instance can start its thread only once."""

    def __init__(self, callback: Callable[[], None], poll_interval_s: float):
        self._callback = callback
        self._poll_interval_s = poll_interval_s
        self._log = logging.getLogger(self.__class__.__name__)

        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        self._log.debug("Polling thread started.")
        while not self._stop_event.is_set():
            try:
                self._callback()
            except Exception as e:
                self._log.exception("Runtime error in poller callback: %s", e)

            self._stop_event.wait(self._poll_interval_s)
        self._log.debug("Polling thread stopped.")

    def start(self) -> None:
        if not self._thread.is_alive():
            self._stop_event.clear()
            self._thread.start()

    def stop(self, timeout_s: float = 1.0) -> None:
        """Wake the thread and wait up to timeout_s. A timeout logs a warning and leaves the callback running."""
        if self._thread.is_alive():
            self._stop_event.set()
            self._thread.join(timeout=timeout_s)
            if self._thread.is_alive():
                self._log.warning("Polling thread did not stop in time.")
