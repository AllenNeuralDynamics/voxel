"""How the vxl command shows log lines in the terminal: the station's in ``vxl start``, the devices' in the Python
shell, and uvicorn's."""

import logging
from typing import Any

from rich.console import Console
from rich.logging import RichHandler

_EXTRA_FIELDS = ("action", "target", "tags", "node_id")
"""The extra fields that :class:`VxlRichHandler` shows in a line. Only these: the fields of uvicorn and of other
libraries stay out."""


class VxlRichHandler(RichHandler):
    """RichHandler that renders extra fields inline and handles uvicorn's levelprefix."""

    def format(self, record: logging.LogRecord) -> str:
        # Handle uvicorn's levelprefix format
        if hasattr(record, "levelprefix"):
            return record.getMessage()

        base = super().format(record)

        # Render known extra fields
        extras = {k: getattr(record, k) for k in _EXTRA_FIELDS if getattr(record, k, None) is not None}
        if extras:
            parts = " ".join(f"{k}={v}" for k, v in extras.items())
            if record.getMessage():
                return f"{base} :: {parts}"
            # Empty message — replace it with the extras
            return base.rstrip() + " " + parts
        return base


def configure_logging(console: Console, level: int) -> None:
    """Show each log line at ``level`` or above on ``console``."""
    logging.basicConfig(
        level=level,
        format="%(name)s: %(message)s",
        datefmt="[%X]",
        handlers=[VxlRichHandler(console=console, rich_tracebacks=True)],
    )


def get_uvicorn_log_config(datefmt: str = "[%X]", access_log_level: str = "WARNING") -> dict[str, Any]:
    """Get uvicorn log configuration that works with VxlRichHandler.

    It configures uvicorn to use VxlRichHandler, which strips ANSI color codes from uvicorn's formatters to prevent
    double formatting (uvicorn's ANSI + Rich's formatting).

    Args:
        datefmt: Date format string (e.g., "[%X]" for time only, "%Y-%m-%d %H:%M:%S" for full)
        access_log_level: Log level for access logs (default: "WARNING" to hide 200 OK logs)

    Returns:
        Log configuration dict for uvicorn.
    """
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {
                "()": "uvicorn.logging.DefaultFormatter",
                "fmt": "%(levelname)s:     %(message)s",
                "datefmt": datefmt,
                "use_colors": False,
            },
            "access": {
                "()": "uvicorn.logging.AccessFormatter",
                "fmt": '%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s',
                "datefmt": datefmt,
                "use_colors": False,
            },
        },
        "handlers": {
            "default": {
                "class": f"{__name__}.VxlRichHandler",
                "rich_tracebacks": True,
                "markup": False,
                "formatter": "default",
            },
            "access": {
                "class": f"{__name__}.VxlRichHandler",
                "rich_tracebacks": True,
                "markup": False,
                "formatter": "access",
            },
        },
        "loggers": {
            "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": ["default"], "level": "INFO", "propagate": False},
            "uvicorn.access": {"handlers": ["access"], "level": access_log_level, "propagate": False},
        },
    }
