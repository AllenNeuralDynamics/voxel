"""`vxl devices` as a Python shell: Python's plain interactive shell (`code`), with the rig's devices in it.

Each device of the rig is a Python name: its properties read and set as attributes, its operations are methods. The
shell's own tools are under 1 name, `rig`: they act on the rig's devices."""

import builtins
import code
import contextlib
import inspect
import keyword
import logging
import rlcompleter
import sys
import time
import traceback
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import Any, override

from rich.console import Console, Group
from rich.live import Live
from rich.logging import RichHandler
from rich.padding import Padding
from rich.text import Text
from rich_toolkit import RichToolkit
from rigup.config import DeviceConfig
from rigup.device import DeviceController

from vxl.settings import voxel_home

from .kit import display
from .kit.display import out, yaml_text
from .kit.style import BLUE, GRAY, grid
from .session import Session, stop

try:
    import readline
except ImportError:  # Windows
    readline = None


class Devices:
    """The rig's devices, opened on first use with the devices they need. Messages go to the vxl look (stderr)."""

    def __init__(self, ui: RichToolkit, session: Session) -> None:
        self.ui, self.session = ui, session

    def controller(self, device_id: str) -> DeviceController[Any]:
        if device_id not in self.session.controllers:
            opened, errors = self.session.open(device_id)
            if opened:
                self.ui.print(f"Opened {', '.join(opened)}", mark="done")
            if errors:
                raise RuntimeError(
                    "; ".join(f"could not open {name}: {problem.msg}" for name, problem in errors.items())
                )
        return self.session.controllers[device_id]

    def run(self, call: Any) -> Any:
        return self.session.run(call)

    def failsafe(self, device_id: str) -> bool:
        """Runs the device's failsafe operations. True when it has some."""
        return bool(self.run(stop(self.session.controllers[device_id])))


class Device:
    """1 device as a Python object. `camera` shows what it has; `camera.exposure_time_ms` reads a value and
    `camera.exposure_time_ms = 20` sets it; `z_axis.move_to(50000)` runs an operation."""

    def __init__(self, devices: Devices, device_id: str) -> None:
        object.__setattr__(self, "_devices", devices)
        object.__setattr__(self, "_id", device_id)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        controller = self._devices.controller(self._id)
        if name in controller.interface.props:
            return self._devices.run(controller.get_props(name))[name].unwrap().value
        if name in controller.interface.operations:
            return Operation(self._devices, self._id, name)
        raise AttributeError(f"{self._id} has no property or operation {name!r}")

    def __setattr__(self, name: str, value: Any) -> None:
        controller = self._devices.controller(self._id)
        info = controller.interface.props.get(name)
        if info is None:
            raise AttributeError(f"{self._id} has no property {name!r}")
        if info.access == "ro":
            raise AttributeError(f"{self._id}.{name} is read-only")
        model = self._devices.run(controller.get_props(name))[name].unwrap()
        if problem := out_of_range(value, model):
            raise ValueError(f"{value} is {problem}; limits: {limits_of(model)}")
        if error := self._devices.run(controller.set_props(**{name: value}))[name].error:
            raise ValueError(error)

    def __dir__(self) -> list[str]:  # what Tab completes after "camera."
        interface = self._devices.controller(self._id).interface
        return [*interface.props, *interface.operations]

    def __repr__(self) -> str:
        return f"<device {self._id}>"

    def __rich__(self) -> Group | Text:  # what the shell prints for a bare `camera`
        return self._table()

    def _table(self) -> Group | Text:
        """Properties (name, value with units, a gray note), then operations as you call them."""
        controller = self._devices.controller(self._id)
        props, operations = controller.interface.props, controller.interface.operations
        if not props and not operations:
            return Text(f"{self._id} has no properties or operations", style=GRAY)
        heading = f"bold {BLUE}"
        blocks: list[Any] = []
        if props:
            results = self._devices.run(controller.get_props(*props))
            rows = grid("", "", GRAY)
            rows.add_row(Text("Properties:", style=heading), "", "")
            for name, info in props.items():
                if (error := results[name].error) is not None:
                    rows.add_row(f"  {name}", Text(error, style="red"), "")
                    continue
                model = results[name].unwrap()
                value = yaml_text(model.value, inline=True) + (f" {info.units}" if info.units else "")
                notes = [note for note in (limits_of(model), "read-only" if info.access == "ro" else "") if note]
                rows.add_row(f"  {name}", value, ", ".join(notes))
            blocks.append(rows)
        if operations:
            calls = [Text("Operations:", style=heading)]
            calls += [Text(f"  {name}{signature(operation)}", no_wrap=True) for name, operation in operations.items()]
            blocks += [Text("")] * bool(blocks) + calls
        return Group(*blocks)


def signature(operation: Any) -> inspect.Signature:
    """An operation's parameters as a Python signature: the device table shows them, and so does inspect."""
    required = set(operation.params.get("required", []))
    return inspect.Signature(
        [
            inspect.Parameter(name, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            if name in required
            else inspect.Parameter(name, inspect.Parameter.POSITIONAL_OR_KEYWORD, default=spec.get("default"))
            for name, spec in operation.params.get("properties", {}).items()
        ]
    )


class Operation:
    """A device's operation, as a method. Ctrl+C while it runs stops it and runs the device's failsafe stop."""

    def __init__(self, devices: Devices, device_id: str, name: str) -> None:
        self._devices, self._id, self.__name__ = devices, device_id, name
        self._info = devices.controller(device_id).interface.operations[name]
        self.__signature__ = signature(self._info)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        controller = self._devices.controller(self._id)
        try:
            return self._devices.run(controller.execute(self.__name__, *args, **kwargs)).unwrap()
        except KeyboardInterrupt:
            stopped = self._devices.failsafe(self._id)
            self._devices.ui.print(f"Stopped {self._id}" if stopped else "Cancelled.", mark="error")
            return None

    def __repr__(self) -> str:
        return f"<operation {self._id}.{self.__name__}{self.__signature__}>"


def out_of_range(value: Any, model: Any) -> str:
    """What is wrong with a value for this property, or "" when it fits."""
    if model.options is not None:
        return "" if value in model.options else "not one of the choices"
    if isinstance(value, bool) or not isinstance(value, int | float):
        return ""
    if model.minimum is not None and value < model.minimum:
        return "below the limit"
    if model.maximum is not None and value > model.maximum:
        return "above the limit"
    return ""


def limits_of(model: Any) -> str:
    """A property's limits in words: its choices, or its range and step."""
    if model.options is not None:
        return ", ".join(yaml_text(option, inline=True) for option in model.options)
    if model.minimum is None and model.maximum is None:
        return ""
    low, high = yaml_text(model.minimum, inline=True), yaml_text(model.maximum, inline=True)
    return f"{low} to {high}" + (f", step {yaml_text(model.step, inline=True)}" if model.step else "")


def python_name(device_id: str) -> bool:
    """Rig ids may hold "-" or start with a digit; only a Python name can be typed in the shell."""
    return device_id.isidentifier() and not keyword.iskeyword(device_id)


class Rig:
    """The shell's own tools, which act on the rig's devices. Type rig to see them and the devices."""

    def __init__(self, devices: Devices) -> None:
        self._devices = devices
        # every device by its id, also an id that is not a Python name: rig.devices["laser-488"]
        self.devices = MappingProxyType({name: Device(devices, name) for name in devices.session.configs})

    def stop(self) -> None:
        """Run the failsafe operations of every open device, the last opened first."""
        for device_id in reversed(self._devices.session.controllers):
            if self._devices.failsafe(device_id):
                self._devices.ui.print(f"Stopped {device_id}", mark="done")

    def watch(self, device: Device, *names: str) -> None:
        """Read properties of a device every 0.5 s, in place, until Ctrl+C. Example: rig.watch(z_axis, "position")"""
        device_id = object.__getattribute__(device, "_id")
        controller = self._devices.controller(device_id)
        props = controller.interface.props
        if not names:
            raise TypeError('watch needs at least 1 property; for example: rig.watch(z_axis, "position")')
        if unknown := [name for name in names if name not in props]:
            raise AttributeError(f"{device_id} has no property {', '.join(unknown)}")

        def frame() -> Padding:
            results = self._devices.run(controller.get_props(*names))
            rows = grid("", "", headings=("Property", "Value"))
            for name in names:
                value = results[name].unwrap().value
                rows.add_row(
                    name, yaml_text(value, inline=True) + (f" {props[name].units}" if props[name].units else "")
                )
            rows.caption, rows.caption_style, rows.caption_justify = "Press Ctrl+C to stop", GRAY, "left"
            return Padding(rows, (0, 0, 0, 2), expand=False)

        try:
            with Live(frame(), console=out, auto_refresh=False) as live:
                while True:
                    time.sleep(0.5)
                    live.update(frame(), refresh=True)
        except KeyboardInterrupt:
            pass

    def __repr__(self) -> str:
        return "<rig tools>"

    def __rich__(self) -> Group:  # what the shell prints for a bare `rig`
        heading = f"bold {BLUE}"
        devices = grid("", GRAY, GRAY)
        devices.add_row(Text("Devices:", style=heading), "", "")
        opened = self._devices.session.controllers
        for name in self.devices:
            target = self._devices.session.configs[name].target.rsplit(".", 1)[-1]
            devices.add_row(f"  {name}", target, "open" if name in opened else "")
        tools = grid("", GRAY)
        tools.add_row(Text("Tools:", style=heading), "")
        for tool in (self.stop, self.watch):
            params = ", ".join(str(param).split(":")[0] for param in inspect.signature(tool).parameters.values())
            tools.add_row(f"  rig.{tool.__name__}({params})", (tool.__doc__ or "").split(". ")[0].rstrip("."))
        tools.add_row('  rig.devices["id"]', "Every device by its id, also an id that is not a Python name")
        return Group(devices, Text(""), tools)


def python_shell(ui: RichToolkit, configs: dict[str, DeviceConfig], title: str, opening: list[str]) -> None:
    """Runs Python's plain shell with the rig's devices in it, until exit() or Ctrl+D; then the devices close. Each
    device is a name (when its id is a Python name), and `rig` holds the tools."""
    configure_logging(ui.console)
    session = Session(configs)
    devices = Devices(ui, session)
    rig = Rig(devices)
    try:
        for device_id in opening:
            try:
                devices.controller(device_id)
            except RuntimeError as error:
                ui.print(str(error), mark="error")
        if left_out := [name for name in session.configs if not python_name(name)]:
            one = len(left_out) == 1
            ui.print(
                f"{', '.join(left_out)} {'is not a Python name' if one else 'are not Python names'}",
                mark="warn",
                detail=f'Run rig.devices["{left_out[0]}"] to use {"it" if one else "them"}',
            )
        ui.print(
            f"{display.count(len(rig.devices), 'device')}, opened on first use",
            mark="info",
            detail="Run rig to see them and the tools",
        )
        names = {name: device for name, device in rig.devices.items() if python_name(name)} | {"rig": rig}
        with line_editing(names, voxel_home() / "devices-history"), shown_the_vxl_way():
            Shell(names, title).interact(banner="", exitmsg="")
    finally:
        for device_id, error in session.close().items():
            ui.print(f"Could not close {device_id}", mark="error", detail=str(error))


class Shell(code.InteractiveConsole):
    """Python's plain shell, with the rig's name as its prompt and each error in 1 line, as Python's last traceback
    lines say it: what went wrong (and where, for a typing mistake), no call stack."""

    def __init__(self, names: dict[str, Any], title: str) -> None:
        super().__init__(names, local_exit=True)  # exit() ends the shell, not vxl
        self.prompts = f"{title}> ", "." * (len(title) + 1) + " "

    @override
    def raw_input(self, prompt: str = "") -> str:
        return input(self.prompts[prompt == sys.ps2])  # interact() gives sys.ps2 after a line that goes on

    @override
    def showtraceback(self) -> None:
        kind, error, _ = sys.exc_info()
        if kind is not None:
            self.write("".join(traceback.format_exception_only(kind, error)))

    @override
    def showsyntaxerror(self, filename: str | None = None, **kwargs: Any) -> None:
        self.showtraceback()


@contextmanager
def line_editing(names: dict[str, Any], history: Path) -> Generator[None]:
    """Tab completes names and attributes, and the lines typed are kept in `history`, as in Python's own shell (its
    site.py binds Tab the same way). Without readline (Windows), the terminal's own line editing."""
    if readline is None:
        yield
        return
    previous = readline.get_completer()
    readline.set_completer(rlcompleter.Completer(names).complete)
    readline.parse_and_bind("bind ^I rl_complete" if readline.backend == "editline" else "tab: complete")
    with contextlib.suppress(OSError):
        readline.read_history_file(history)
    try:
        yield
    finally:
        readline.set_completer(previous)
        with contextlib.suppress(OSError):
            readline.write_history_file(history)


@contextmanager
def shown_the_vxl_way() -> Generator[None]:
    """A device or `rig` that the shell prints shows as a vxl table; anything else as Python prints it."""

    def show(value: Any) -> None:
        if value is None or not hasattr(type(value), "__rich__"):
            sys.__displayhook__(value)
            return
        builtins.__dict__["_"] = value  # what the shell does for a value it prints
        out.print(value)

    previous, sys.displayhook = sys.displayhook, show
    try:
        yield
    finally:
        sys.displayhook = previous


def configure_logging(console: Console) -> None:
    """Warnings and errors of the devices' loggers, printed above the prompt."""
    terminal = RichHandler(console=console, show_time=False, show_path=False)
    terminal.setFormatter(logging.Formatter("%(name)s: %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[terminal])
