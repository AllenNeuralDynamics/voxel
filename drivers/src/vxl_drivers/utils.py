"""Utilities shared by Voxel hardware drivers."""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any, cast


def thread_safe_singleton[T](func: Callable[..., T]) -> Callable[..., T]:
    """Cache exactly one result from a function across concurrent callers."""
    lock = threading.Lock()
    instance: T | None = None

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> T:
        nonlocal instance
        if instance is None:
            with lock:
                if instance is None:
                    instance = func(*args, **kwargs)
        return cast("T", instance)

    return wrapper


@dataclass
class MinMaxProp:
    """A camera setting as the camera reports it: its value and the lowest and highest it takes."""

    val: float
    min: float
    max: float


@dataclass
class MinMaxIncProp(MinMaxProp):
    """A camera setting that also moves in steps of ``inc``."""

    inc: float = 1.0


__all__ = ["MinMaxIncProp", "MinMaxProp", "thread_safe_singleton"]
