from collections.abc import Mapping, Sequence
from typing import SupportsInt


def ax(a: str) -> str:
    return a.strip().upper()


def fmt_axes(axes: Sequence[str]) -> str:
    return " ".join(ax(a) for a in axes)


def fmt_q_axes(axes: Sequence[str]) -> str:
    return " ".join(f"{ax(a)}?" for a in axes)


def int_fields(**fields: SupportsInt | None) -> dict[str, int]:
    """Omit unset parameters and send plain integers, including 0 or 1 for booleans."""
    return {key: int(value) for key, value in fields.items() if value is not None}


def fmt_kv(kv: Mapping[str, object]) -> str:
    def _fmt(v: object) -> str:
        if isinstance(v, float):
            return f"{v:.6f}"
        return str(v)

    return " ".join(f"{ax(k)}={_fmt(v)}" for k, v in kv.items())


def line(verb: str, payload: str | None = None, addr: int | None = None) -> bytes:
    prefix = f"{addr}" if addr is not None else ""
    p = (payload or "").strip()
    body = f"{verb}{(' ' + p) if p else ''}"
    return f"{prefix}{body}\r".encode("ascii")
