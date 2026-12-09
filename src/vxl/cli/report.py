"""The CLI's terminal output: colored lines, and the report of a check, as text or as JSON."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol, TextIO

from rich.console import Console
from rich.text import Text
from vxlib.issues import Level


class Terminal:
    """Where the commands write: ``OUT`` and ``ERR`` color their lines in a terminal and write plain text to a pipe or
    a file. Both follow ``sys.stdout`` and ``sys.stderr`` as they are when a line is written."""

    OUT = Console(highlight=False, soft_wrap=True)
    ERR = Console(stderr=True, highlight=False, soft_wrap=True)
    LEVEL_STYLES: ClassVar[dict[Level, str]] = {Level.FATAL: "bold red", Level.ERROR: "red", Level.WARNING: "yellow"}

    @staticmethod
    def short(path: Path) -> str:
        """``path``, with the home folder written as ``~``."""
        home = Path.home()
        return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)

    @classmethod
    def done(cls, text: str | Text) -> None:
        """A line that says a command did what it was asked."""
        cls.OUT.print(Text.assemble(("✓ ", "green"), text))

    @classmethod
    def next(cls, *steps: str) -> None:
        """The usual next step after a command, as commands or short phrases."""
        cls.OUT.print(
            Text.assemble(("Next: ", "dim"), *[(step, "bold") if step.startswith("vxl ") else step for step in steps])
        )

    @classmethod
    def error(cls, text: str) -> None:
        """A line that says why a command did not do what it was asked."""
        cls.ERR.print(Text(text, style="red"))


class Finding(Protocol):
    """1 thing wrong in a target: a code, a message, its place in the files, and how much it refuses."""

    @property
    def code(self) -> str | None: ...

    @property
    def msg(self) -> str: ...

    @property
    def loc(self) -> Sequence[str | int]: ...

    @property
    def level(self) -> Level: ...


@dataclass(frozen=True)
class CheckedTarget:
    """1 file or folder that was checked, and what is wrong in it."""

    path: Path
    ok: bool
    findings: Sequence[Finding] = ()


def write_report(targets: Sequence[CheckedTarget], *, as_json: bool, output: TextIO, nothing: str) -> None:
    """Write each target and its findings, as text or as JSON. ``nothing`` is what the text says when there are no
    targets."""
    if as_json:
        payload = {
            "ok": all(target.ok for target in targets),
            "targets": [
                {
                    "path": str(target.path),
                    "ok": target.ok,
                    "violations": [{"code": f.code, "msg": f.msg, "loc": list(f.loc)} for f in target.findings],
                }
                for target in targets
            ],
        }
        json.dump(payload, output, indent=2)
        output.write("\n")
        return
    console = Console(file=output, highlight=False, soft_wrap=True)
    if not targets:
        console.print(nothing)
        return
    for index, target in enumerate(targets):
        verdict = ("valid", "green") if target.ok else ("invalid", "red")
        console.print(Text.assemble((Terminal.short(target.path), "bold"), ": ", verdict))
        for finding in target.findings:
            location = ".".join(str(part) for part in finding.loc)
            console.print(
                Text.assemble(
                    "  - ",
                    (f"{finding.level.name.lower()} ", Terminal.LEVEL_STYLES.get(finding.level, "")),
                    (f"[{finding.code}] " if finding.code else "", "dim"),
                    (f"{location}: " if location else "", "dim"),
                    finding.msg.replace("\n", "\n    "),
                )
            )
        if index != len(targets) - 1:
            console.print()
    valid = sum(target.ok for target in targets)
    invalid = len(targets) - valid
    console.print()
    console.print(
        Text.assemble(
            f"Checked {len(targets)}: ",
            (f"{valid} valid", "green" if valid else ""),
            ", ",
            (f"{invalid} invalid", "red" if invalid else ""),
        )
    )


__all__ = ["CheckedTarget", "Finding", "Terminal", "write_report"]
