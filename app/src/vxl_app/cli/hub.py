"""`vxl hub`: see the hub's stations, invite one, or remove one; export the hub's setup to a JSON or YAML file, and
import one. It runs on the hub's computer, and asks the hub in this computer's server, which ``vxl start`` runs: the
server is the only writer of the hub's records."""

import datetime as dt
import http.client
import json
from pathlib import Path
from typing import Annotated, Any, Literal, get_args

import typer
from rich_toolkit import RichToolkit
from vxlib.cli import (
    GRAY,
    Command,
    CommandError,
    Group,
    Json,
    MissingFlagError,
    NoInput,
    Yes,
    bad,
    called,
    confirm,
    count,
    grid,
    interactive,
    toolkit,
    yaml_text,
)
from vxlib.files import YamlDocument, atomic_write

from vxl_app.cli import computer
from vxl_app.hub.export import SECTIONS
from vxl_app.hub.people import Role
from vxl_app.settings import HUB_PREFIX, HubComputer, HubSettings, StationComputer

app = typer.Typer(
    add_completion=False,  # vxl itself has the completion options
    cls=Group,
    invoke_without_command=True,
    epilog="""
        vxl hub  # See the hub's stations
        vxl hub invite "open-top 2"  # Make a join code for a station
        vxl hub remove "open-top 2" --yes  # Take a station out of the hub
        vxl hub export setup.yaml  # Write the hub's setup to a file
        vxl hub import setup.yaml  # Add what a setup file has to the hub
    """,
)

Name = Annotated[str, typer.Argument(help="The station's name in the hub", metavar="NAME")]


def need_hub() -> StationComputer | HubComputer:
    """This computer's settings. Stops when this computer runs no hub: no hub of its own."""
    settings = computer.settings()
    if not isinstance(settings, StationComputer | HubComputer) or not isinstance(settings.hub, HubSettings):
        raise CommandError("This computer runs no hub.", "Run vxl setup on the hub's computer", code=1)
    return settings


def ask_hub(method: str, path: str, body: Any = None, *, text: bytes | None = None, prefix: str = HUB_PREFIX) -> Any:
    """The hub's answer to 1 call to this computer's server, at the port of ``voxel.yaml``, as JSON: ``body`` as JSON,
    or ``text`` as it is. ``path`` is under ``prefix``: the hub's own routes, or the Hub routes. Stops when the hub
    does not run, answers what is not JSON, or refuses the call."""
    port = need_hub().server.port
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    sent = text if text is not None else json.dumps(body).encode() if body is not None else None
    try:
        connection.request(method, prefix + path, body=sent, headers={"Content-Type": "application/json"})
        answer = connection.getresponse()
        status, data = answer.status, answer.read()
    except OSError:
        raise CommandError("The hub does not run.", "Start it first: vxl start", code=1) from None
    finally:
        connection.close()
    try:
        found = json.loads(data) if data else None
    except ValueError as error:
        hint = f"Another program may use port {port}: see server.port in voxel.yaml"
        raise CommandError(f"The answer at port {port} is not a Voxel hub's.", hint, code=1) from error
    if status >= 400:
        detail = found.get("detail") if isinstance(found, dict) else None
        raise CommandError(f"{detail or f'The hub answered {status}.'}", None, code=1)
    return found


@app.callback()
def hub(ctx: typer.Context, as_json: Json = False) -> None:
    """See the hub's stations, invite one, or remove one.

    Runs on the hub's computer."""
    if ctx.invoked_subcommand:
        if as_json:
            hint = "Put --json after the command, as in vxl hub invite NAME --json"
            raise CommandError(
                f"--json of vxl hub lists the stations: it does nothing for {ctx.invoked_subcommand}.", hint, code=2
            )
        return
    local_id = need_hub().id
    listed, invited = ask_hub("GET", "/stations")["items"], ask_hub("GET", "/join-codes")["items"]
    if as_json:
        items = [
            {key: station[key] for key in ("id", "name", "host", "version")}
            | {"local": station["id"] == local_id, "last_seen": shown_time(station["last_seen_at"])}
            for station in listed
        ]
        codes = [{"name": code["name"], "expires": shown_time(code["expires_at"])} for code in invited]
        typer.echo(json.dumps({"stations": items, "invited": codes}, indent=2))
        return
    with toolkit() as ui:
        if not listed and not invited:
            ui.print("The hub has no station yet.", mark="info", detail='vxl hub invite "NAME"')
            return
        rows = grid(GRAY, "", "")
        for station in listed:
            where = "this computer" if station["id"] == local_id else station["host"] or "not linked yet"
            rows.add_row(station["name"], where, f"seen {shown_time(station['last_seen_at']) or 'never'}")
        for code in invited:
            rows.add_row(code["name"], "invited", f"code works until {shown_time(code['expires_at'])}")
        ui.print(rows)


@app.command(
    cls=Command,
    epilog="""
        vxl hub invite "open-top 2"  # Print a join code for the station open-top 2
        vxl hub invite "open-top 2" --json  # The same, as JSON
    """,
)
def invite(name: Name, as_json: Json = False) -> None:
    """Make a join code for a station.

    The code works once, for 1 hour. On the station, run vxl setup --join CODE. A new code for the same name replaces
    the old one."""
    settings = need_hub()
    if not settings.server.on_network:
        hint = "Run vxl setup --network, so other stations can reach this computer"
        raise CommandError("This computer is open to itself only.", hint, code=1)
    code = ask_hub("POST", "/join-codes", {"name": name})["code"]
    port = settings.server.port
    addresses = [f"{host}:{port}/{code}" for host in computer.network_hosts()]
    if as_json:
        typer.echo(json.dumps({"name": name, "code": code, "addresses": addresses}, indent=2))
        return
    with toolkit() as ui:
        ui.print(f"Join code for {name}", mark="done", detail="works once, for 1 hour: use an address that works there")
        for address in addresses:
            ui.print(f"  {address}")
        ui.print_line()
        ui.print(f"On the station, run: vxl setup --join {addresses[0]}", mark="info")


@app.command(
    cls=Command,
    epilog="""
        vxl hub remove "open-top 2"  # Ask, then take open-top 2 out of the hub
        vxl hub remove "open-top 2" --yes  # The same, without asking
    """,
)
def remove(name: Name, yes: Yes = False, no_input: NoInput = False) -> None:
    """Take a station out of the hub.

    Its token stops working, and its next uplink is refused. The hub keeps the replica of its records. Asks first;
    without a person, give --yes."""
    settings = need_hub()
    person = interactive(no_input)
    with toolkit() as ui:
        remove_station(ui, name, person, yes, settings.id)


def remove_station(ui: RichToolkit, name: str, person: bool, yes: bool, local_id: str) -> None:
    named = [station["id"] for station in ask_hub("GET", "/stations")["items"] if station["name"] == name]
    if not named:
        raise CommandError(f"The hub has no station named {name}.", "See them with vxl hub", code=1)
    if local_id in named:
        raise CommandError(f"{name} is the station of this computer: it stays in its hub.", None, code=1)
    if not yes and not person:
        raise MissingFlagError("--yes")
    if not yes and not confirm(ui, f"Remove {name} from the hub?", False, "its token stops working"):
        ui.print("Nothing removed.", mark="info")
        return
    ask_hub("DELETE", f"/stations/{named[0]}")
    ui.print(f"Removed {name}", mark="done")


type Format = Literal["json", "yaml"]

FORMATS: dict[str, Format] = {".json": "json", ".yaml": "yaml", ".yml": "yaml"}
"""The format of a setup file, by the end of its name."""

SECTION_WORDS = {
    "stores": "store",
    "people": "person",
    "metadata_types": "metadata type",
    "folder_layouts": "folder layout",
}
"""How a person reads 1 item of each section."""


@app.command(
    cls=Command,
    epilog="""
        vxl hub export setup.yaml  # Write the hub's setup to hub.yaml
        vxl hub export stores.json --only stores  # Write the stores only
        vxl hub export --format yaml  # Print it as YAML
    """,
)
def export(
    file: Annotated[
        Path | None, typer.Argument(help="A .json, .yaml or .yml file to write; leave out to print", metavar="FILE")
    ] = None,
    only: Annotated[
        str | None, typer.Option(help=f"The sections to write, with commas: {', '.join(SECTIONS)}", metavar="SECTIONS")
    ] = None,
    format_: Annotated[Format | None, typer.Option("--format", help="How to print it: json or yaml")] = None,
) -> None:
    """Write the hub's setup to a JSON or YAML file: its stores, people, metadata types, folder layouts.

    vxl hub import reads the file again, in this hub or another. Samples and procedures
    stay out: copy hub/records.sqlite3 to keep them. Stations and join codes stay out too. The name of FILE picks its
    format; without FILE, it prints JSON."""
    sections = _sections(only)
    if file is not None and format_ is not None:
        raise bad("--format", "it picks how to print: the name of FILE picks the format of the file")
    if file is not None and file.suffix not in FORMATS:
        raise CommandError(f"{file} is not a .json, .yaml or .yml file.", None, code=2)
    need_hub()
    found = ask_hub("GET", f"/setup?only={','.join(sections)}")
    chosen = FORMATS[file.suffix] if file is not None else format_ or "json"
    text = json.dumps(found, indent=2) + "\n" if chosen == "json" else yaml_text(found)
    if file is None:
        typer.echo(text, nl=False)
        return
    atomic_write(file, text)
    held = ", ".join(count(len(found[section]), SECTION_WORDS[section]) for section in sections)
    with toolkit() as ui:
        ui.print(f"Wrote {called(file)}", mark="done", detail=held)


@app.command(
    name="import",
    cls=Command,
    epilog="""
        vxl hub import setup.yaml  # Show what it adds and changes, ask, then import it
        vxl hub import setup.json --yes  # The same, without asking
        vxl hub import exaspim.schema.json  # Add a metadata type, or its next version
    """,
)
def import_file(
    file: Annotated[
        Path,
        typer.Argument(
            help="A setup file (.json, .yaml or .yml), or the *.schema.json file of a metadata type", metavar="FILE"
        ),
    ],
    yes: Annotated[bool, typer.Option("--yes", help="Import without asking; needed without a person")] = False,
    no_input: NoInput = False,
) -> None:
    """Add what a setup file has to the hub: each item that is new is added, and each item that differs is changed.

    It never deletes. It shows each change and asks first; without a person, give --yes. vxl hub export writes a
    setup file. A *.schema.json file adds 1 metadata type, or its next version when the file changed: make it with the
    Python class of the type, as python -m <module>."""
    body = hub_file(file)
    need_hub()
    if not yes and not interactive(no_input):
        raise MissingFlagError("--yes")
    with toolkit() as ui:
        planned = ask_hub("POST", "/setup:previewImport", body)
        changes = [item for item in planned if item["outcome"] != "unchanged"]
        if not changes:
            ui.print("The hub has all of it already.", mark="info", detail=count(len(planned), "item"))
            return
        rows = grid("", GRAY, "")
        for item in changes:
            verb = "Add" if item["outcome"] == "added" else "Change"
            rows.add_row(verb, SECTION_WORDS[item["section"]], item["name"])
        ui.print(rows)
        if same := len(planned) - len(changes):
            ui.print(f"{count(same, 'item')} the same", mark="info")
        if not yes and not confirm(ui, f"Import {count(len(changes), 'change')}?", True):
            ui.print("Nothing imported.", mark="info")
            return
        done = ask_hub("POST", "/setup:import", body)
        changed = sum(item["outcome"] != "unchanged" for item in done)
        ui.print(f"Imported {count(changed, 'change')}", mark="done")


def hub_file(file: Path) -> Any:
    """The setup file in ``file``, as JSON data. A *.schema.json file is a setup file of 1 metadata type. YAML 1.2 reads
    each JSON file too, so 1 reader reads both."""
    if not file.is_file() or file.suffix not in FORMATS:
        raise CommandError(f"{file} is not a .json, .yaml or .yml file.", None, code=2)
    try:
        found = json.loads(json.dumps(YamlDocument.read(file).data, default=str))  # a YAML date is text in JSON
    except ValueError as error:
        raise CommandError(f"{file} is not JSON or YAML", None, code=2) from error
    return {"metadata_types": [found]} if file.name.endswith(".schema.json") else found


def _sections(only: str | None) -> tuple[str, ...]:
    """The sections that --only names; every section without it."""
    if only is None:
        return SECTIONS
    names = tuple(name.strip() for name in only.split(",") if name.strip())
    if unknown := [name for name in names if name not in SECTIONS]:
        raise bad("--only", f"{', '.join(unknown)}: no such section", f"Give {', '.join(SECTIONS)}")
    return names


def shown_time(micros: int | None) -> str | None:
    """A stored time as a person reads it, in the time zone of this computer; ``None`` for no time."""
    if micros is None:
        return None
    return dt.datetime.fromtimestamp(micros / 1e6).astimezone().strftime("%Y-%m-%d %H:%M")


people_app = typer.Typer(
    cls=Group,
    invoke_without_command=True,
    epilog="""
        vxl hub people  # See the people
        vxl hub people add "Ana Lopez" --role manager  # Add a person
        vxl hub people merge "Anna" --into "Ana Lopez"  # Make 2 names 1 person
        vxl hub people unmerge "Anna"  # Make them 2 people again
    """,
)
app.add_typer(people_app, name="people")

PersonName = Annotated[str, typer.Argument(help="The person's name, or their id", metavar="NAME")]


@people_app.callback()
def people(ctx: typer.Context, as_json: Json = False) -> None:
    """See the people, and change them.

    Anyone may add their name at a station; the Hub takes them in. A merge makes 2 names 1 person, and keeps the
    records of both."""
    if ctx.invoked_subcommand:
        return
    need_hub()
    found = ask_hub("GET", "/people")
    if as_json:
        typer.echo(json.dumps(found, indent=2))
        return
    names = {person["id"]: person["name"] for person in found}
    with toolkit() as ui:
        if not found:
            ui.print("The Hub has no people yet.", mark="info", detail='vxl hub people add "NAME"')
            return
        rows = grid(GRAY, "", "")
        for person in found:
            merged = person["merged_into"]
            state = f"merged into {names.get(merged, merged)}" if merged else ""
            if person["left_at"] is not None:
                state = f"left {shown_time(person['left_at'])}"
            rows.add_row(person["name"], person["role"], state)
        ui.print(rows)


@people_app.command(cls=Command, epilog='vxl hub people add "Ana Lopez" --role manager  # Add a manager')
def add(
    name: Annotated[str, typer.Argument(help="The person's name", metavar="NAME")],
    role: Annotated[str, typer.Option(help="admin, manager, operator, viewer or client")] = "operator",
) -> None:
    """Add a person."""
    if role not in (roles := get_args(Role.__value__)):
        raise CommandError(f"{role} is no role.", f"Give {', '.join(roles)}", code=2)
    need_hub()
    person = ask_hub("POST", "/people", {"name": name, "role": role})
    with toolkit() as ui:
        ui.print(f"Added {person['name']}", mark="done", detail=person["role"])


@people_app.command(cls=Command, epilog='vxl hub people merge "Anna" --into "Ana Lopez"  # Anna is Ana Lopez now')
def merge(name: PersonName, into: Annotated[str, typer.Option(help="The person they are", metavar="NAME")]) -> None:
    """Make 2 names 1 person: the records of NAME count as the records of --into."""
    need_hub()
    person, kept = _person(name), _person(into)
    ask_hub("POST", f"/people/{person['id']}:merge", {"into": kept["id"]})
    with toolkit() as ui:
        ui.print(f"Merged {person['name']} into {kept['name']}", mark="done")


@people_app.command(cls=Command, epilog='vxl hub people unmerge "Anna"  # Anna is their own person again')
def unmerge(name: PersonName) -> None:
    """Make a merged name its own person again."""
    need_hub()
    person = _person(name)
    ask_hub("POST", f"/people/{person['id']}:unmerge")
    with toolkit() as ui:
        ui.print(f"{person['name']} is their own person again", mark="done")


def _person(name: str) -> dict[str, Any]:
    """The person whose id or name is ``name``. Stops when there is none, or more than 1."""
    found = [person for person in ask_hub("GET", "/people") if name in (person["id"], person["name"])]
    if not found:
        raise CommandError(f"The Hub has no person named {name}.", "See them with vxl hub people", code=1)
    if len(found) > 1:
        ids = ", ".join(person["id"] for person in found)
        raise CommandError(f"{len(found)} people are named {name}.", f"Give 1 id: {ids}", code=1)
    return found[0]
