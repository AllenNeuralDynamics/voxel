"""``vxl instrument``: listing the station's instruments and the templates they can start from, creating one, and
checking some by name."""

import sys
from importlib import resources
from importlib.resources.abc import Traversable
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.text import Text
from vxlib.issues import Problem
from vxlib.schema import check_identifier

from vxl._utils.files import load_yaml
from vxl.instrument.folder import InstrumentFolder
from vxl.station.codes import StationIssueCode
from vxl.station.config import StationConfig
from vxl.station.errors import RejectedError
from vxl.system import load_voxel_env

from .report import CheckedTarget, Terminal, write_report


class Templates:
    """Instrument templates loaded from a Python package or a YAML file."""

    @staticmethod
    def shipped(package: str = "vxl_spim") -> dict[str, Traversable]:
        """YAML templates in a package's templates folder, keyed by package/name."""
        if not all(part.isidentifier() for part in package.split(".")):
            return {}
        try:
            spec = find_spec(package)
        except ModuleNotFoundError as error:
            if error.name == package or (error.name and package.startswith(f"{error.name}.")):
                return {}
            raise
        if spec is None or spec.submodule_search_locations is None:
            return {}
        folder = resources.files(package) / "templates"
        if not folder.is_dir():
            return {}
        return {
            f"{package}/{file.name.removesuffix('.yaml')}": file
            for file in sorted(folder.iterdir(), key=lambda entry: entry.name)
            if file.name.endswith(".yaml") and file.is_file()
        }

    @classmethod
    def load(cls, template: str) -> dict[str, Any]:
        """A template by its shipped name, or from a YAML file at that path. Raise ``ValueError`` when neither
        exists."""
        package = template.rpartition("/")[0]
        resource = cls.shipped(package).get(template)
        if resource is not None:
            with resources.as_file(resource) as path:
                return load_yaml(path)
        path = Path(template)
        if path.is_file():
            return load_yaml(path)
        names = ", ".join(cls.shipped()) or "none"
        raise ValueError(f"No template '{template}'; shipped templates: {names}")

    @classmethod
    def describe(cls, name: str) -> str:
        """A shipped template's first comment line, which says what it describes."""
        first = cls.shipped()[name].read_text(encoding="utf-8").partition("\n")[0]
        return first.removeprefix("#").strip() if first.startswith("#") else ""

    @classmethod
    def complete(cls, incomplete: str) -> list[str]:
        """The shipped template names that start with ``incomplete``, for shell completion."""
        return [name for name in cls.shipped() if name.startswith(incomplete)]


class InstrumentCommands:
    """The ``vxl instrument`` command. Each method is 1 subcommand; its docstring is the subcommand's help."""

    DOCS = "https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/configuration/create-an-instrument.md"

    def __init__(self) -> None:
        self.app = typer.Typer(
            name="instrument",
            help="List, create and check the station's instruments.",
            epilog=f"Docs: {self.DOCS}",
            no_args_is_help=True,
            rich_markup_mode="markdown",
        )
        self.app.command("list", epilog="Example: vxl instrument list")(self.list_instruments)
        self.app.command("templates", epilog="Example: vxl instrument templates")(self.list_templates)
        self.app.command("create", epilog="Example: vxl instrument create demo --template vxl_spim/z-step")(self.create)
        self.app.command("check", epilog="Example: vxl instrument check demo")(self.check)

    @staticmethod
    def root() -> Path:
        """The station's instruments folder."""
        return StationConfig.station_dir() / "instruments"

    @staticmethod
    def complete_names(incomplete: str) -> list[str]:
        """The installed instrument names that start with ``incomplete``, for shell completion."""
        load_voxel_env()
        root = InstrumentCommands.root()
        names = sorted(path.stem for path in root.glob("*.voxel")) if root.is_dir() else []
        return [name for name in names if name.startswith(incomplete)]

    def list_instruments(self) -> None:
        """List the station's instruments, and whether each passes its checks."""
        load_voxel_env()
        root = self.root()
        folders = sorted(root.glob("*.voxel")) if root.is_dir() else []
        if not folders:
            Terminal.OUT.print(f"No instruments in {Terminal.short(root)}")
            Terminal.next("vxl instrument create demo --template vxl_spim/z-step")
            return
        width = max(len(folder.stem) for folder in folders)
        for folder in folders:
            problems = InstrumentFolder.read(folder).problems
            if not problems:
                status = ("valid", "green")
            else:
                worst = max(problem.level for problem in problems)
                status = (f"{len(problems)} problem{'s' if len(problems) != 1 else ''}", Terminal.LEVEL_STYLES[worst])
            Terminal.OUT.print(Text.assemble(folder.stem.ljust(width), "  ", status))

    def list_templates(self) -> None:
        """List the templates shipped with SPIM."""
        names = list(Templates.shipped())
        if not names:
            Terminal.OUT.print("No templates are installed.")
            return
        width = max(len(name) for name in names)
        for name in names:
            Terminal.OUT.print(Text.assemble((name.ljust(width), "bold"), "  ", (Templates.describe(name), "dim")))

    def create(
        self,
        name: Annotated[
            str, typer.Argument(metavar="NAME", help="The new instrument's name: letters, digits, _ and -.")
        ],
        template: Annotated[
            str,
            typer.Option(
                help="A shipped template, such as vxl_spim/z-step, or a YAML file.", autocompletion=Templates.complete
            ),
        ],
    ) -> None:
        """Create an instrument from a template.

        Writes the folder `<name>.voxel` under the station's instruments folder, and gives the instrument its own ID.
        Exits with 2 when the name, the template or the folder is refused.
        """
        load_voxel_env()
        try:
            check_identifier(name, "Instrument name")
            folder = InstrumentFolder.create(Templates.load(template), name, self.root())
        except (ValueError, RejectedError) as error:
            Terminal.error(str(error))
            raise typer.Exit(2) from None
        Terminal.done(Text.assemble("Created instrument ", (name, "bold"), f" in {Terminal.short(folder.home)}"))
        for problem in folder.problems:
            Terminal.OUT.print(
                Text.assemble(
                    "  - ", (problem.level.name.lower(), Terminal.LEVEL_STYLES[problem.level]), f" {problem.msg}"
                )
            )
        Terminal.next("open it in the station app, or run ", f"vxl instrument check {name}")

    def check(
        self,
        names: Annotated[
            list[str],
            typer.Argument(metavar="NAMES", help="The instruments to check, by name.", autocompletion=complete_names),
        ],
        as_json: Annotated[bool, typer.Option("--json", help="Write the report as JSON.")] = False,
    ) -> None:
        """Check instruments by name, without opening any device.

        Exits with 0 when all pass, 1 when one has problems, and 2 when a name has no instrument.
        """
        load_voxel_env()
        root = self.root()
        targets: list[CheckedTarget] = []
        missing = False
        for name in names:
            path = root / f"{name}.voxel"
            if not path.is_dir():
                missing = True
                problem = Problem(code=StationIssueCode.TARGET_NOT_FOUND, msg=f"No instrument '{name}' in {root}")
                targets.append(CheckedTarget(path, ok=False, findings=(problem,)))
                continue
            folder = InstrumentFolder.read(path)
            targets.append(CheckedTarget(path, ok=folder.ok, findings=tuple(folder.problems)))
        write_report(targets, as_json=as_json, output=sys.stdout, nothing="Nothing to check.")
        if missing:
            raise typer.Exit(2)
        if not all(target.ok for target in targets):
            raise typer.Exit(1)


__all__ = ["InstrumentCommands", "Templates"]
