"""The life of a program: the callback that ends a piece of work, and ending with the program that started it."""

import os
import signal
import stat
import threading
from collections.abc import Callable

type Teardown = Callable[[], None]


def end_with_parent() -> None:
    """Stop this program (SIGTERM, as `vxl start` stops a child) when the program that started it ends, also when
    that one is killed. `vxl start` gives each child a pipe (or a socket) as its stdin, which closes when `vxl start`
    ends. A program whose stdin is neither (a terminal, or /dev/null under a service manager) keeps running."""
    try:
        mode = os.fstat(0).st_mode
    except OSError:  # no stdin at all
        return
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):  # asyncio gives a socket pair on macOS
        return

    def wait() -> None:
        while os.read(0, 4096):  # b"" when the pipe closes; os.read takes no lock that blocks the exit
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=wait, name="end-with-parent", daemon=True).start()


__all__ = ["Teardown", "end_with_parent"]
