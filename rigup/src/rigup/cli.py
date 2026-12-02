import argparse
import sys
from collections.abc import Sequence

from rigup.node import serve_node


def main(argv: Sequence[str] | None = None) -> None:
    """Parse the command line and run it: a command, then a subcommand. A bare ``rigup`` or command prints its help."""
    parser = argparse.ArgumentParser(prog="rigup", description="Host and drive devices across machines.")
    parser.set_defaults(parser=parser)
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    node = commands.add_parser(
        "node", help="host devices for a remote rig", description="host devices for a remote rig"
    )
    node.set_defaults(parser=node)
    start = node.add_subparsers(dest="subcommand", metavar="<subcommand>").add_parser(
        "start", help="start a node daemon"
    )
    start.add_argument("node_id", help="node identifier, as named in the rig config")
    start.add_argument("--address", "-a", required=True, help="ZMQ bind address, such as tcp://0.0.0.0:5555")
    start.add_argument("--debug", action="store_true", help="enable debug logging")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    match args.command, getattr(args, "subcommand", None):
        case (None, _) | (_, None):
            args.parser.print_help()
        case "node", "start":
            serve_node(args.node_id, args.address, debug=args.debug)
        case command, subcommand:
            raise AssertionError(f"Unhandled command: {command} {subcommand}")


__all__ = ["main"]
