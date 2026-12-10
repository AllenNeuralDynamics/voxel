"""Editing files in the person's editor, the way `git commit` does: check, show the changes, ask, save."""

import os
import shlex
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from rich.text import Text
from rich_toolkit import RichToolkit

from . import display
from .ask import CommandError, confirm, pick
from .style import GRAY


def edit(
    ui: RichToolkit,
    person: bool,
    files: dict[str, str],
    folder: str,
    check: Callable[[Path, dict[str, str]], bool],
    show: Callable[[dict[str, str]], None],
    target: Path,
) -> dict[str, str] | None:
    """Edits copies of `files` (name -> text) in a temporary `folder` until they pass `check`, shows the changes, and
    asks before saving. Returns the texts to save, or None when nothing is saved: no change, or the person chose
    Cancel or No. Stops (exit 1) on an editor error, or on problems with no `person` to choose. The editor is
    $VISUAL, else $EDITOR, else vi; it may be a script, so it runs with or without a person."""
    editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
    keep = "keep the old file" if len(files) == 1 else "keep the old files"
    with tempfile.TemporaryDirectory(prefix=f"{target.stem}-") as temp:
        root = Path(temp) / folder
        root.mkdir(parents=True, exist_ok=True)
        paths = {name: root / name for name in files}
        for name, path in paths.items():
            path.write_text(files[name])
        while True:
            if subprocess.run([*editor, *map(str, paths.values())], check=False).returncode != 0:  # noqa: S603 (the person's own editor)
                raise CommandError(f"{editor[0]} stopped with an error. Nothing saved.", code=1)
            new = {name: path.read_text() for name, path in paths.items()}
            if new == files:
                ui.print("No changes.", mark="info")
                return None
            if not check(root, new):
                ui.print_line()
                if not person:
                    raise CommandError("Nothing saved.", code=1)
                if not pick(ui, "What now?", [(True, "Edit again", ""), (False, "Cancel", keep)], True):
                    ui.print("Nothing saved.", mark="info")
                    return None
                continue
            show(new)
            if not person or confirm(ui, f"Write {display.called(target)}?", True):
                return new
            ui.print(Text("  Opening the editor again, with your changes.", style=GRAY))
            ui.print_line()
