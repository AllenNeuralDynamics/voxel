"""``vxl node``: hosting devices on this computer for a station on another one."""

from importlib.metadata import version
from typing import Annotated

import typer
from rich.text import Text
from rigup.node import serve_node

from vxl.system import load_voxel_env, voxel_home

from .report import Terminal


class NodeCommands:
    """The ``vxl node`` command. Each method is 1 subcommand; its docstring is the subcommand's help."""

    DOCS = "https://github.com/AllenNeuralDynamics/voxel/blob/main/docs/configuration/devices-and-nodes.md"

    def __init__(self) -> None:
        self.app = typer.Typer(
            name="node",
            help="Host devices for a station on this computer.",
            epilog=f"Docs: {self.DOCS}",
            no_args_is_help=True,
            rich_markup_mode="markdown",
        )
        self.app.command("start", epilog="Example: vxl node start camera_2 --address tcp://0.0.0.0:5555")(self.start)

    def start(
        self,
        node_id: Annotated[
            str, typer.Argument(metavar="NODE_ID", help="The node's ID, as the instrument's `rig.yaml` names it.")
        ],
        address: Annotated[
            str, typer.Option("--address", "-a", help="The address to listen on, such as tcp://0.0.0.0:5555.")
        ],
        debug: Annotated[bool, typer.Option("--debug", help="Log debug messages.")] = False,
    ) -> None:
        """Start a device node that a station connects to.

        Runs until it is stopped with Ctrl+C. The station sends the node its devices when the instrument opens.
        """
        load_voxel_env()
        Terminal.OUT.print()
        Terminal.OUT.print(Text.assemble(("Voxel", "bold"), f" {version('vxl')} · node ", (node_id, "bold")))
        Terminal.OUT.print()
        Terminal.OUT.print(Text.assemble("  ", ("Address", "bold"), "  ", (address, "cyan")))
        Terminal.OUT.print(Text.assemble("  ", ("Folder ", "bold"), "  ", Terminal.short(voxel_home())))
        Terminal.OUT.print()
        Terminal.OUT.print("Waiting for a station. Press Ctrl+C to stop.", style="dim")
        serve_node(node_id, address, debug=debug)


__all__ = ["NodeCommands"]
