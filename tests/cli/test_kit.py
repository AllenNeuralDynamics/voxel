"""The toolkit's own elements, key by key, with no terminal."""

from rich_toolkit.menu import Option

from vxl.cli.kit import Checkboxes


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
