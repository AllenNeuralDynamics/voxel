"""Generate the CLI, configuration, problem code, and package API references for the docs site."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from contextlib import suppress
from importlib import import_module
from inspect import cleandoc
from io import StringIO
from pathlib import Path
from shutil import which
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any, ClassVar, get_args

# CLI-only generation runs in the app environment, where Griffe is optional.
if TYPE_CHECKING:
    from collections.abc import Mapping

    import griffe


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "web/docs"
OUTPUT = DOCS / ".generated/api"
PACKAGES = json.loads((DOCS / "api.json").read_text(encoding="utf-8"))
KIT = "voxel-kit"
CODES = re.compile(r"^class \w+\(IssueCode\):", re.MULTILINE)
"""A module that defines an enum of problem codes."""


def write_cli() -> None:
    page = DOCS / ".generated/reference/cli.md"
    docs = subprocess.run(
        [sys.executable, "-m", "typer", "vxl_app.cli.main", "utils", "docs", "--name", "vxl", "--title", "CLI"],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "COLUMNS": "120", "NO_COLOR": "1"},
    ).stdout
    # Typer writes each usage line as a console block with a "$" prompt, and a required argument in braces. The docs
    # app draws its own prompt, and the page writes a required argument bare, as POSIX usage lines do: `NAME`.
    docs = docs.replace("```console\n$ ", "```bash\n")
    docs = re.sub(r"^(vxl .*)$", lambda line: re.sub(r"\{([A-Z_]+)\}", r"\1", line[1]), docs, flags=re.MULTILINE)
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(f"{docs.strip()}\n", encoding="utf-8")


class ConfigReference:
    """One Markdown section per field of a configuration file, from the file's JSON schema and an example file. A
    section gives the field's description, its type and limits, whether it is required or its default, and a YAML
    snippet with the field in place, taken from the example or else from the default. A map's entries take the name
    ``<name>`` in headings and the example's key in snippets. The page starts with the model's docstring and a line
    that links to the explanation, and the full example follows the fields."""

    TYPES: ClassVar[dict[str, str]] = {
        "string": "text",
        "integer": "whole number",
        "number": "number",
        "boolean": "true or false",
        "object": "settings",
        "uuid": "UUID",
        "path": "path",
    }

    def __init__(
        self, schema: dict[str, Any], example: dict[str, Any], example_text: str, notes: Mapping[str, str] = {}
    ) -> None:
        self._schema = schema
        self._example = example
        self._example_text = example_text
        self._notes = notes

    def markdown(self, title: str, explained: str) -> str:
        """The page: ``title``, the model's docstring, the ``explained`` line, the field sections, then the full
        example."""
        lines = [f"# {title}", ""]
        if description := self._schema.get("description"):
            lines += [description, ""]
        lines += [explained, ""]
        lines += self._fields([], [], self._schema, self._example, level=2)
        lines += ["## Full example", "", "```yaml", self._example_text.strip(), "```"]
        return "\n".join(lines) + "\n"

    def _resolve(self, node: dict[str, Any]) -> dict[str, Any]:
        if "$ref" not in node:
            return node
        target = self._schema["$defs"][node["$ref"].split("/")[-1]]
        return {**target, **{key: value for key, value in node.items() if key != "$ref"}}

    def _entry_variants(self, node: dict[str, Any], sample: Any, path: list[str]) -> list[str]:
        """Show the different shapes of a named entry, with a real example of each when available."""
        entries = node.get("additionalProperties")
        if not isinstance(entries, dict):
            return []
        entry = self._resolve(entries)
        values = sample if isinstance(sample, dict) else {}
        if "oneOf" not in entry:
            name = next(iter(values), "<name>")
            return self._entry_variants(entry, values.get(name), [*path, name])
        lines = []
        for option in entry["oneOf"]:
            shape = self._resolve(option)
            props = shape["properties"]
            tag = entry.get("discriminator", {}).get("propertyName")
            title = (
                f"`{tag}: {props[tag]['const']}`"
                if tag
                else re.sub(r"(?<=[a-z])(?=[A-Z])", " ", shape["title"]).capitalize()
            )
            lines += [f"**{title}**", "", shape.get("description", "").replace("``", "`"), ""]
            for key, field in props.items():
                schema = self._resolve(field)
                info = schema.get("description") or self._type(schema)
                required = " (required)" if key in shape.get("required", []) else ""
                lines.append(f"- `{key}`{required} — {info}")
            lines.append("")
            for name, value in values.items():
                if (
                    isinstance(value, dict)
                    and set(shape.get("required", [])) <= value.keys()
                    and (not tag or value.get(tag) == props[tag]["const"])
                ):
                    lines += ["```yaml", self._snippet([*path, name], value), "```", ""]
                    break
        return lines

    def _fields(
        self, path: list[str], sample_path: list[str], parent: dict[str, Any], example: Any, *, level: int
    ) -> list[str]:
        properties: dict[str, Any] = parent.get("properties", {})
        known = example if isinstance(example, dict) else {}
        order = [key for key in known if key in properties] + [key for key in properties if key not in known]
        lines: list[str] = []
        for key in order:
            node = self._resolve(properties[key])
            value = known.get(key)
            required = key in parent.get("required", [])
            lines += self._section([*path, key], [*sample_path, key], node, value, required=required, level=level)
            lines += self._entry_variants(node, value, [*sample_path, key])
            entries = node.get("additionalProperties")
            if isinstance(entries, dict) and "$ref" in entries:
                name = next(iter(value), "<name>") if isinstance(value, dict) and value else "<name>"
                entry = value.get(name) if isinstance(value, dict) else None
                lines += self._fields(
                    [*path, key, "<name>"], [*sample_path, key, name], self._resolve(entries), entry, level=3
                )
            elif "properties" in node:
                lines += self._fields([*path, key], [*sample_path, key], node, value, level=3)
            elif "discriminator" in node:
                lines += self._options([*path, key], [*sample_path, key], node, value)
            elif isinstance(node.get("items"), dict) and "$ref" in node["items"]:
                entry = value[0] if isinstance(value, list) and value else None
                items = self._resolve(node["items"])
                lines += self._fields([*path, f"{key}[]"], [*sample_path, f"{key}[]"], items, entry, level=3)
        return lines

    def _section(
        self, path: list[str], sample_path: list[str], node: dict[str, Any], value: Any, *, required: bool, level: int
    ) -> list[str]:
        lines = [f"{'#' * level} `{'.'.join(path)}`", ""]
        if description := node.get("description"):
            lines += [description.replace("``", "`"), ""]
        if "properties" in node or (
            isinstance(node.get("additionalProperties"), dict) and "$ref" in node["additionalProperties"]
        ):
            if required:
                lines += ["- Required", ""]
            return lines
        lines.append(f"- Type: {', '.join([self._type(node), *self._limits(node)])}")
        default = node.get("default")
        if required:
            lines.append("- Required")
        elif "default" in node and not isinstance(default, (dict, list)):
            lines.append(f"- Default: `{json.dumps(default)}`")
        if note := self._notes.get(".".join(path)):
            lines.append(f"- {note}")
        lines.append("")
        if any(part.endswith("[]") for part in sample_path):
            return lines
        sample = value if value is not None else default
        # A single named entry shows how to write a map without repeating the whole rig.
        if isinstance(sample, dict) and sample and "additionalProperties" in node:
            name = next(iter(sample))
            sample = {name: sample[name]}
        if sample is not None and len(str(sample)) <= 180:
            lines += ["```yaml", self._snippet(sample_path, sample), "```", ""]
        return lines

    def _options(self, path: list[str], sample_path: list[str], node: dict[str, Any], value: Any) -> list[str]:
        """The choices of a field that takes one of several settings, told apart by one key, such as ``kind``."""
        options = [self._resolve(option) for option in node.get("oneOf", node.get("anyOf", []))]
        key = node.get("discriminator", {}).get("propertyName", "kind")
        lines = [f"Set `{key}` to one of these values:", ""]
        for option in options:
            choice = option.get("properties", {}).get(key, {}).get("const") or option.get("properties", {}).get(
                key, {}
            ).get("default")
            lines.append(f"- `{choice}`: {option.get('description', '')}".rstrip())
        lines.append("")
        for option in options:
            choice = option.get("properties", {}).get(key, {}).get("default")
            extra = {name: field for name, field in option.get("properties", {}).items() if name != key}
            if extra:
                chosen = value if isinstance(value, dict) and value.get(key) == choice else None
                lines += [f"With `{key}: {choice}`:", ""]
                lines += self._fields(path, sample_path, {"properties": extra}, chosen, level=3)
        return lines

    def _type(self, node: dict[str, Any]) -> str:
        if "enum" in node:
            return " or ".join(f"`{value}`" for value in node["enum"])
        if node.get("type") == "array":
            if items := node.get("prefixItems"):
                return "[" + ", ".join(self._type(item) for item in items) + "]"
            return "a list of " + self._type(self._resolve(node.get("items", {})))
        if "const" in node:
            return f"`{json.dumps(node['const'])}`"
        if "discriminator" in node:
            return f"settings, chosen by `{node['discriminator']['propertyName']}`"
        if "anyOf" in node:
            return " or ".join(dict.fromkeys(self._type(self._resolve(option)) for option in node["anyOf"]))
        entries = node.get("additionalProperties")
        if node.get("type") == "object" and isinstance(entries, dict):
            what = self._type(self._resolve(entries))
            return f"a map of names to {what}"
        kind = node.get("format") or node.get("type") or "object"
        return self.TYPES.get(kind, kind)

    @staticmethod
    def _limits(node: dict[str, Any]) -> list[str]:
        limits = {
            "exclusiveMinimum": "above {}",
            "minimum": "at least {}",
            "exclusiveMaximum": "below {}",
            "maximum": "at most {}",
            "minLength": "at least {} character",
        }
        found = [text.format(node[key]) for key, text in limits.items() if key in node]
        return [f"{text}s" if text.endswith("character") and node["minLength"] != 1 else text for text in found]

    @staticmethod
    def _snippet(path: list[str], value: Any) -> str:
        from ruamel.yaml.comments import CommentedMap  # noqa: PLC0415

        for key in reversed(path):
            value = CommentedMap({key: value})
            value.fa.set_block_style()
        return _yaml_text(value)


def _yaml_text(value: Any) -> str:
    from ruamel.yaml import YAML  # noqa: PLC0415

    stream = StringIO()
    writer = YAML()
    writer.default_flow_style = None
    writer.dump(value, stream)
    return stream.getvalue().rstrip()


def write_config() -> None:
    from vxl_app.settings import StationComputer  # noqa: PLC0415
    from vxl_spim.config import SPIMConfig  # noqa: PLC0415
    from vxl_spim.state import SPIMState  # noqa: PLC0415
    from vxlib.files import YamlDocument  # noqa: PLC0415

    reference = Path("reference/config-files")
    voxel = ROOT / "docs" / reference / "voxel.yaml"
    template = ROOT / "instruments/spim/src/vxl_spim/templates/z-step.yaml"
    document = YamlDocument.read(template)
    shipped, editable = document.data, document.editable()
    pages = (
        (
            "voxel",
            "voxel.yaml",
            StationComputer,
            YamlDocument.read(voxel).data,
            voxel.read_text(encoding="utf-8"),
            "[Install a station](../../configuration/install-a-station.md) explains how `vxl setup` writes it.",
        ),
        (
            "rig",
            "rig.yaml",
            SPIMConfig,
            shipped["rig"],
            _yaml_text(editable["rig"]),
            "[Instrument configuration](../../configuration/instrument-files.md) explains how its parts work together.",
        ),
        (
            "state",
            "state.json",
            SPIMState,
            shipped["default"],
            _yaml_text(editable["default"]),
            "[Concepts](../../overview/concepts.md#instruments) explains how it relates to `default.yaml`.",
        ),
    )
    notes = {"plan": "Only in `state.json`: `default.yaml` cannot hold it"}
    for name, title, model, data, source, explained in pages:
        schema = model.model_json_schema(mode="validation", by_alias=True)
        page = ConfigReference(schema, data, source, notes if name == "state" else {}).markdown(title, explained)
        # A draft until it is reviewed, like the written pages.
        text = f"---\nstate: draft\n---\n\n{page}"
        path = DOCS / ".generated" / reference / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")


def write_codes() -> None:
    """The problem codes page: one section per enum of codes, found in every module of each package that defines one
    (a class made from ``IssueCode``), in package order. Pydantic's error types follow."""
    from pydantic_core.core_schema import ErrorType  # noqa: PLC0415
    from vxlib.issues import Issue, IssueCode  # noqa: PLC0415

    lines = ["---\nstate: draft\n---", "# Problem codes", markdown(Issue.__doc__ or "")]
    for config in PACKAGES.values():
        source = ROOT / config["source"]
        for path in sorted(source.rglob("*.py")):
            if not CODES.search(path.read_text(encoding="utf-8")):
                continue
            module = import_module(".".join(path.relative_to(source.parent).with_suffix("").parts))
            for enum in vars(module).values():
                if not (isinstance(enum, type) and issubclass(enum, IssueCode) and enum.__module__ == module.__name__):
                    continue
                rows = ["| Code | Meaning |", "| --- | --- |"]
                for member in enum:
                    retired = "**Retired.** " if member.retired else ""
                    rows.append(f"| `{member.value}` | {retired}{member.explanation.replace('|', r'\|')} |")
                heading = f"## {enum.__name__.removesuffix('IssueCode')} codes"
                lines += [heading, markdown(enum.__doc__ or ""), "\n".join(rows)]
    lines += [
        "## Validation codes",
        markdown(IssueCode.__doc__ or "").split("\n\n")[-1],
        "[Pydantic's validation errors](https://docs.pydantic.dev/latest/errors/validation_errors/) explain each.",
        "\n".join(f"- `validation.{kind}`" for kind in get_args(ErrorType)),
    ]
    text = "\n\n".join(lines) + "\n"
    path = DOCS / ".generated/reference/problem-codes.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


def collect() -> dict[str, griffe.Module]:
    """Visit namespace packages too, including the drivers' cameras and axes folders."""
    import griffe  # noqa: PLC0415

    collection = griffe.ModulesCollection()
    packages = {}
    for slug, config in PACKAGES.items():
        if slug == KIT:
            continue
        root = ROOT / config["source"]
        files = {
            path for path in root.rglob("*.py") if not {"sdk", "vendor"}.intersection(path.relative_to(root).parts)
        }
        dirs = {parent for path in files for parent in path.parents if parent == root or root in parent.parents}
        modules: dict[Path, griffe.Module] = {}
        for folder in sorted(dirs, key=lambda path: (len(path.parts), path)):
            parent = modules.get(folder.parent)
            init = folder / "__init__.py"
            if init in files:
                module = griffe.visit(
                    folder.name, init, init.read_text(encoding="utf-8"), parent=parent, modules_collection=collection
                )
            else:
                module = griffe.Module(folder.name, filepath=[folder], parent=parent, modules_collection=collection)
            (parent if parent is not None else collection).set_member(module.name, module)
            modules[folder] = module
        for file in sorted(files):
            if file.name != "__init__.py":
                parent = modules[file.parent]
                module = griffe.visit(
                    file.stem, file, file.read_text(encoding="utf-8"), parent=parent, modules_collection=collection
                )
                parent.set_member(module.name, module)
        packages[slug] = modules[root]
    return packages


def submodules(module: griffe.Module) -> list[griffe.Module]:
    import griffe  # noqa: PLC0415

    return sorted(
        (m for m in module.members.values() if isinstance(m, griffe.Module) and not m.name.startswith("_")),
        key=lambda m: m.name,
    )


def exports(module: griffe.Module) -> list[tuple[str, griffe.Object | griffe.Alias]]:
    import griffe  # noqa: PLC0415

    names = (
        module.exports
        if module.exports is not None
        else [name for name, obj in module.members.items() if not name.startswith("_") and not obj.is_alias]
    )
    result: list[tuple[str, griffe.Object | griffe.Alias]] = []
    for name in sorted(names, key=str):
        if not isinstance(name, str):
            raise ValueError(f"Cannot determine the exported names in {module.path}.__all__ from {name}")
        obj = module.members[name]
        if isinstance(obj, griffe.Alias):
            # External re-exports retain their qualified import when their dependency is absent.
            with suppress(griffe.AliasResolutionError):
                obj = obj.final_target
        if not isinstance(obj, griffe.Module):
            result.append((name, obj))
    return result


def type_params(obj: griffe.Object) -> str:
    parts = []
    for param in obj.type_parameters:
        prefix = {"type-var-tuple": "*", "param-spec": "**"}.get(param.kind.value, "")
        bound = f": {param.bound}" if param.bound is not None else ""
        default = f" = {param.default}" if param.default is not None else ""
        parts.append(f"{prefix}{param.name}{bound}{default}")
    return f"[{', '.join(parts)}]" if parts else ""


def declaration(name: str, obj: griffe.Object | griffe.Alias) -> str:
    import griffe  # noqa: PLC0415

    if isinstance(obj, griffe.Alias):
        module, _, original = obj.target_path.rpartition(".")
        rename = f" as {name}" if name != original else ""
        return f"from {module} import {original}{rename}"
    if isinstance(obj, griffe.Function):
        signatures = []
        for fn in obj.overloads or [obj]:
            prefix = "async " if "async" in fn.labels else ""
            signatures.append(f"{prefix}def {fn.signature(name=name + type_params(fn))}")
        decorators = [f"@{label}" for label in ("classmethod", "staticmethod") if label in obj.labels]
        return "\n".join([*decorators, *signatures])
    if isinstance(obj, griffe.Class):
        bases = f"({', '.join(map(str, obj.bases))})" if obj.bases else ""
        return f"class {name}{type_params(obj)}{bases}"
    if isinstance(obj, griffe.TypeAlias):
        return f"type {name}{type_params(obj)} = {obj.value}"
    if isinstance(obj, griffe.Attribute):
        annotation = f": {obj.annotation}" if obj.annotation is not None else ""
        if "property" in obj.labels:
            return f"@property\ndef {name}()" + (f" -> {obj.annotation}" if annotation else "")
        value = f" = {obj.value}" if obj.value is not None and "instance-attribute" not in obj.labels else ""
        return f"{name}{annotation}{value}"
    return name


def prose(obj: griffe.Object | griffe.Alias) -> str:
    import griffe  # noqa: PLC0415

    if isinstance(obj, griffe.Alias) or obj.docstring is None:
        return ""
    return markdown(obj.docstring.value)


def markdown(docstring: str) -> str:
    # Existing Python docstrings use both Markdown and reStructuredText inline code.
    text = re.sub(r"(?<!`)``([^`\n]+)``(?!`)", r"`\1`", cleandoc(docstring))
    return re.sub(r":(?:class|meth|func|attr|mod|data):`~?([^`]+)`", r"`\1`", text)


def block(name: str, obj: griffe.Object | griffe.Alias) -> list[str]:
    return [f"```python\n{declaration(name, obj)}\n```", prose(obj)]


def python_pages(module: griffe.Module, slug: str) -> dict[str, str]:
    import griffe  # noqa: PLC0415

    base = f"/packages/{slug}/api"
    modules = [module]
    for parent in modules:
        modules.extend(submodules(parent))
    members = {m.path: exports(m) for m in modules}
    # The first (shortest public) import path owns the class page. Other exports link to it.
    classes: dict[str, str] = {}
    pages = {}
    for m in modules:
        parts = m.path.split(".")[1:]
        for name, obj in members[m.path]:
            if isinstance(obj, griffe.Class):
                classes.setdefault(obj.path, "/".join([*parts, name]))
    for m in modules:
        folder = "/".join(m.path.split(".")[1:])
        lines = [f"# {m.path}" if folder else f"# {slug} API", prose(m)]
        children = submodules(m)
        if children:
            lines += [
                "## Modules",
                "\n".join(
                    f"- [`{child.path}`]({base}/{child.path.partition('.')[2].replace('.', '/')})" for child in children
                ),
            ]
        links = []
        for name, obj in members[m.path]:
            if isinstance(obj, griffe.Class):
                target = classes[obj.path]
                links.append(f"- [`{name}`]({base}/{target})")
                if target.rpartition("/")[0] == folder and target.rpartition("/")[2] == name:
                    content = [f"# {m.path}.{name}", *block(name, obj)]
                    bases = [
                        f"[`{expr}`]({base}/{classes[expr.canonical_path]})"
                        for expr in obj.bases
                        if isinstance(expr, griffe.Expr) and expr.canonical_path in classes
                    ]
                    if bases:
                        content.append("Bases: " + ", ".join(bases))
                    for member, item in obj.members.items():
                        if (member.startswith("_") and member != "__init__") or isinstance(item, griffe.Alias):
                            continue
                        content.extend([f"## `{member}`", *block(member, item)])
                    pages[f"{target}.md"] = "\n\n".join(filter(None, content))
        if links:
            lines += ["## Classes", "\n".join(links)]
        for name, obj in members[m.path]:
            if not isinstance(obj, griffe.Class):
                lines.extend([f"## `{name}`", *block(name, obj)])
        pages[f"{folder}/index.md" if folder else "index.md"] = "\n\n".join(filter(None, lines))
    return pages


def publish(slug: str, pages: dict[str, str]) -> None:
    folder = OUTPUT / slug
    prefix = "---\nstate: draft\n---\n\n" if PACKAGES[slug]["draft"] else ""
    for address, body in pages.items():
        path = folder / address
        text = f"{prefix}{body.rstrip()}\n"
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as temp:
            temp.write(text)
        Path(temp.name).replace(path)
    for path in folder.rglob("*.md"):
        if path.relative_to(folder).as_posix() not in pages:
            path.unlink(missing_ok=True)
    print(f"{slug}: {len(pages)} pages")


def write_api(wanted: list[str]) -> None:
    packages = collect() if any(slug != KIT for slug in wanted) else {}
    for slug in wanted:
        if slug == KIT:
            node = which("node")
            if node is None:
                raise SystemExit("Node.js is required for the @voxel/kit reference")
            result = subprocess.run(
                [node, "scripts/kit-api.mjs"], cwd=DOCS, capture_output=True, check=False, text=True
            )
            if result.returncode:
                raise SystemExit(result.stderr)
            pages = json.loads(result.stdout)
        else:
            pages = python_pages(packages[slug], slug)
        publish(slug, pages)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, epilog="Omit the target to generate all references.")
    parser.set_defaults(packages=[])
    targets = parser.add_subparsers(dest="target")
    targets.add_parser("cli", help="generate the Voxel CLI reference")
    targets.add_parser("config", help="generate the configuration field references")
    targets.add_parser("codes", help="generate the problem code reference")
    api = targets.add_parser("api", help="generate package API references")
    api.add_argument("packages", nargs="*", metavar="PACKAGE", help="packages to regenerate (default: all)")
    args = parser.parse_args()

    if args.target in (None, "cli"):
        write_cli()
    if args.target in (None, "config"):
        write_config()
    if args.target in (None, "codes"):
        write_codes()
    if args.target in (None, "api"):
        wanted = args.packages or list(PACKAGES)
        if unknown := set(wanted) - set(PACKAGES):
            api.error(f"unknown packages: {', '.join(sorted(unknown))}. Available: {', '.join(PACKAGES)}")
        write_api(wanted)


if __name__ == "__main__":
    main()
