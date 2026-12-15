"""The toolkit's own elements, key by key, with no terminal."""

import io
from collections.abc import Callable

from rich.console import Console
from rich_toolkit import RichToolkit
from rich_toolkit.menu import Option
from vxlib.cli import Checkboxes, Style


def boxes() -> Checkboxes:
    options = [Option({"value": name, "name": name}) for name in ("station", "lab", "nodes")]
    return Checkboxes("What does this computer run?", options, {"station", "lab"}, alone=2)


def test_checking_the_box_that_runs_alone_unchecks_the_others() -> None:
    box = boxes()

    for key in "jj ":  # down, down, Space
        box.handle_key(key)
    assert box.checked == {2}

    for key in "k ":  # up, Space
        box.handle_key(key)
    assert box.checked == {1}


def test_no_box_checked_is_an_error_until_a_box_is_checked() -> None:
    box = boxes()
    box.checked = set()

    box.on_validate()  # Enter
    assert box.validation_message == "Check at least 1 box"

    box.handle_key(" ")
    assert box.valid  # the style shows the message only while `valid` is False


def drawn(width: int, how_far: Callable[[], tuple[float, str]]) -> list[str]:
    """A progress with a bar and a hint, drawn once on a terminal `width` columns wide."""
    style, out = Style(), io.StringIO()
    style.console = Console(file=out, width=width, color_system=None)
    waiting = RichToolkit(style=style).progress("Measuring", bar=how_far, detail="Ctrl+C stops it")
    style.console.print(style.render_progress(waiting))
    return out.getvalue().splitlines()


def test_a_bar_fills_what_the_line_leaves_and_goes_when_too_little_is_left() -> None:
    """A tool can't know the terminal's width, so the style draws the bar each time from the width it has."""
    asked: list[float] = []

    def how_far() -> tuple[float, str]:
        asked.append(0.5)
        return 0.5, "2/4, ends 17:42 (3 min)"

    wide, narrow = drawn(62, how_far), drawn(30, how_far)

    assert wide[1:] == ["  " + "━" * 17 + "─" * 17 + "  2/4, ends 17:42 (3 min)", "  Ctrl+C stops it"]
    assert narrow[1:] == ["  2/4, ends 17:42 (3 min)", "  Ctrl+C stops it"]
    assert len(asked) == 2
