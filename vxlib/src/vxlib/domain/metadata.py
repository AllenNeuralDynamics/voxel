"""Lab metadata schemas, sample selections and operators shared by instruments and the Hub."""

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal, Self, get_args

import rfc8785
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from vxlib.schema import FrozenModel

type AppliesTo = Literal["sample", "procedure"]
"""What a metadata schema describes."""


APPLIES_TO = "x-voxel-applies-to"
"""The word in a schema file that names its kind."""


EDITABLE = "x-voxel-editable"
"""The mark of a field that stays editable after imaging."""


def editable(**kwargs: Any) -> Any:
    """A field that stays editable after imaging, such as notes. Other fields are fixed once an acquisition used
    them."""
    extra = dict(kwargs.pop("json_schema_extra", None) or {})
    extra[EDITABLE] = True
    return Field(**kwargs, json_schema_extra=extra)


class LabMetadata(BaseModel):
    """The base of every metadata class. Subclass 1 of its 2 kinds, never this class itself."""

    model_config = ConfigDict(extra="forbid")
    applies_to: ClassVar[AppliesTo]

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        if not hasattr(cls, "applies_to"):  # only the 2 kinds set it
            kinds = "SampleMetadata or ProcedureMetadata"
            raise TypeError(f"{cls.__name__} subclasses LabMetadata: subclass {kinds}")

    @classmethod
    def schema_document(cls) -> dict[str, Any]:
        """The class as the JSON Schema that the hub imports."""
        return {**cls.model_json_schema(), APPLIES_TO: cls.applies_to}


class SampleMetadata(LabMetadata):
    """The metadata of a sample, such as a mouse, a brain or a slab."""

    applies_to = "sample"


class ProcedureMetadata(LabMetadata):
    """The metadata of a procedure that a person does to samples, such as a perfusion or an imaging."""

    applies_to = "procedure"


class ImagingMetadata(ProcedureMetadata):
    """Voxel's built-in imaging procedure, and the base of an instrument's own, such as exaSPIM imaging. A station
    fills it in for each task of an acquisition."""

    model_config = ConfigDict(title="Imaging")

    notes: str = editable(default="", description="Notes on the imaging")


def save_schema(cls: type[LabMetadata], path: Path) -> Path:
    """Write ``cls`` as a schema file at ``path``, which ends in ``.schema.json``, and give it back."""
    if not path.name.endswith(".schema.json"):
        raise ValueError(f"{path.name} does not end in .schema.json")
    path.write_text(json.dumps(cls.schema_document(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


IMAGING_TYPE_ID = "voxel-imaging"
"""The id of Voxel's built-in Imaging procedure type. Its version 1 is :func:`imaging_schema`."""


type MetadataPath = tuple[str | int, ...]
"""Where a value is in a task's metadata: a field name, then the field of a group, or the place in a list."""


_KINDS: dict[str, AppliesTo] = {kind: kind for kind in get_args(AppliesTo.__value__)}
"""Each kind of row that a metadata type applies to, by its name."""


def canonical_json(document: Mapping[str, Any]) -> bytes:
    """``document`` as RFC 8785 canonical JSON: the same bytes for the same JSON on every computer."""
    return rfc8785.dumps(document)


def schema_hash(document: Mapping[str, Any]) -> str:
    """The key of a schema: the SHA-256 of its canonical JSON, as 64 hex digits."""
    return hashlib.sha256(canonical_json(document)).hexdigest()


class MetadataSchema:
    """1 version of a lab metadata schema: its JSON Schema ``body``, with the checks that Voxel uses. Raises
    :class:`ValueError` for a body that is no metadata schema: not a JSON Schema, no ``title``, no
    ``x-voxel-applies-to``, or not an object."""

    def __init__(self, body: Mapping[str, Any]) -> None:
        try:
            Draft202012Validator.check_schema(body)
        except SchemaError as error:
            raise ValueError(f"not a JSON Schema: {error.message}") from None
        title, kind = body.get("title"), body.get(APPLIES_TO)
        if not isinstance(title, str) or not title.strip():
            raise ValueError("a metadata schema needs a title: the name of its type")
        applies_to = _KINDS.get(kind) if isinstance(kind, str) else None
        if applies_to is None:
            raise ValueError(f"{APPLIES_TO} must be sample or procedure, not {kind!r}")
        if body.get("type") != "object":
            raise ValueError('a metadata schema describes an object: give "type": "object"')
        self.body: dict[str, Any] = json.loads(json.dumps(body))
        self.title: str = title.strip()
        self.applies_to: AppliesTo = applies_to
        self.hash = schema_hash(self.body)
        self._validator = Draft202012Validator(self.body)

    @classmethod
    def read(cls, text: str | bytes) -> Self:
        """The schema in the text of a ``*.schema.json`` file. Raises :class:`ValueError` like the class."""
        try:
            body = json.loads(text)
        except ValueError as error:
            raise ValueError("not JSON") from error
        if not isinstance(body, dict):
            raise ValueError("a metadata schema is a JSON object")
        return cls(body)

    def problems(self, values: Mapping[str, Any]) -> list[tuple[MetadataPath, str]]:
        """Each way ``values`` breaks the schema, as the path of the value and a message. A missing required field
        is a problem at that field."""
        return self._problems(values, missing=True)

    def draft_problems(self, values: Mapping[str, Any]) -> list[tuple[MetadataPath, str]]:
        """:meth:`problems`, without the required fields that ``values`` leaves out: a task may be saved before it is
        filled in."""
        return self._problems(values, missing=False)

    def _problems(self, values: Mapping[str, Any], *, missing: bool) -> list[tuple[MetadataPath, str]]:
        found: list[tuple[MetadataPath, str]] = []
        self._collect(self._validator.iter_errors(dict(values)), found, missing=missing)
        return sorted(found, key=lambda problem: tuple(map(str, problem[0])))

    def _collect(
        self, errors: Iterable[ValidationError], found: list[tuple[MetadataPath, str]], *, missing: bool
    ) -> None:
        for error in errors:
            path = tuple(error.absolute_path)
            if error.validator in ("anyOf", "oneOf") and error.context:  # such as a group that may be left out
                branches: dict[Any, list[ValidationError]] = {}
                for inner in error.context:
                    branches.setdefault(inner.relative_schema_path[0], []).append(inner)
                closest = min(branches.values(), key=lambda inner: sum(e.validator != "required" for e in inner))
                self._collect(closest, found, missing=missing)
            elif error.validator != "required":
                found.append((path, error.message))
            elif missing and isinstance(error.instance, Mapping) and isinstance(error.validator_value, list):
                # 1 error for each missing field, each naming all
                for name in error.validator_value:
                    problem = ((*path, name), f"{_title(self.body, (*path, name))} is empty.")
                    if name not in error.instance and problem not in found:
                        found.append(problem)

    def defaults(self) -> dict[str, Any]:
        """The value of each field that has a default: the metadata of a new task."""
        return self.fitted({})

    def editable_fields(self) -> set[str]:
        """The fields that stay editable after imaging."""
        return {name for name, field in self._fields().items() if field.get(EDITABLE) is True}

    def fitted(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Keep compatible values over the new defaults. Fit named groups field by field, lists and free maps whole."""

        def fit(group: Mapping[str, Any], saved: Mapping[str, Any], defaults: Mapping[str, Any]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for name, field in group.get("properties", {}).items():
                if name in defaults:
                    result[name] = defaults[name]
                elif "default" in field:
                    result[name] = field["default"]
                if name not in saved:
                    continue
                value = saved[name]
                child = _group(self.body, field)
                if child is not None and isinstance(value, Mapping):
                    default = result.get(name)
                    result[name] = fit(child, value, default if isinstance(default, Mapping) else {})
                elif not any(self._validator.descend(value, field)):
                    result[name] = value
            return result

        return fit(self.body, values, {})

    def replaced_fields(self, before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
        """Labels of populated fields lost or reset by a type change, using the old form's names."""
        labels: list[str] = []

        def visit(group: Mapping[str, Any], old: Mapping[str, Any], new: Mapping[str, Any], prefix: str) -> None:
            for name, value in old.items():
                if value in (None, "", [], {}):
                    continue
                field = group.get("properties", {}).get(name, {})
                label = prefix + field.get("title", name.replace("_", " ").capitalize())
                kept = new.get(name)
                child = _group(self.body, field)
                if child is not None and isinstance(value, Mapping):
                    visit(child, value, kept if isinstance(kept, Mapping) else {}, f"{label} / ")
                elif type(value) is not type(kept) or value != kept:
                    labels.append(label)

        visit(self.body, before, after, "")
        return labels

    def merged(self, values: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
        """``values`` with ``changes`` over them. A group (a field whose schema names its fields) is changed field by
        field; any other value, such as a map of free keys or a list, is replaced whole. A change to ``None`` leaves
        the field out, so that a required field can be emptied again."""
        return _merged(self.body, self.body, values, changes)

    def _fields(self) -> dict[str, Any]:
        properties = self.body.get("properties", {})
        return properties if isinstance(properties, dict) else {}

    def __eq__(self, other: object) -> bool:
        return isinstance(other, MetadataSchema) and other.hash == self.hash

    def __hash__(self) -> int:
        return hash(self.hash)

    def __repr__(self) -> str:
        return f"MetadataSchema({self.title!r}, {self.hash[:12]})"


def imaging_schema() -> MetadataSchema:
    """Voxel's built-in Imaging schema, version 1 of :data:`IMAGING_TYPE_ID`: :class:`ImagingMetadata` as JSON Schema.
    Labs keep version 1 by its hash, so a test checks that the hash stays the same."""
    return MetadataSchema(ImagingMetadata.schema_document())


def _merged(
    body: Mapping[str, Any], node: Mapping[str, Any], values: Mapping[str, Any], changes: Mapping[str, Any]
) -> dict[str, Any]:
    merged, fields = dict(values), node.get("properties", {})
    for name, change in changes.items():
        value, group = merged.get(name), _group(body, fields.get(name))
        if change is None:
            merged.pop(name, None)
        elif group is not None and isinstance(value, Mapping) and isinstance(change, Mapping):
            merged[name] = _merged(body, group, value, change)
        else:
            merged[name] = change
    return merged


def _group(body: Mapping[str, Any], node: Any) -> Mapping[str, Any] | None:
    """The object schema that names its fields that ``node`` describes, through a ``$ref`` or a branch of ``anyOf``
    (as for a group that may be left out); ``None`` for any other schema, such as a map of free keys."""
    node = _resolved(body, node)
    if not isinstance(node, Mapping):
        return None
    if isinstance(node.get("properties"), Mapping):
        return node
    return next((found for branch in node.get("anyOf", []) if (found := _group(body, branch)) is not None), None)


def _title(body: Mapping[str, Any], path: Sequence[str | int]) -> str:
    """The title of the field at ``path``, or its name when it has none."""
    node: Any = body
    for part in path:
        group = _group(body, node)
        node = None if isinstance(part, int) or group is None else group["properties"].get(part)
    node = _resolved(body, node)
    title = node.get("title") if isinstance(node, Mapping) else None
    return title if isinstance(title, str) else str(path[-1]).replace("_", " ").capitalize()


def _resolved(body: Mapping[str, Any], node: Any) -> Any:
    """``node``, or the definition that its local ``$ref`` (``#/$defs/...``) points at."""
    if isinstance(node, Mapping) and isinstance(ref := node.get("$ref"), str) and ref.startswith("#/$defs/"):
        return body.get("$defs", {}).get(ref.removeprefix("#/$defs/"), node)
    return node


class MetadataSchemaRef(FrozenModel):
    """1 version of a metadata type of a LIMS, such as ``("exaspim-imaging", 2)``."""

    type_id: str = Field(min_length=1)
    version: int = Field(ge=1)


class MetadataSchemaChoice(MetadataSchemaRef):
    """The metadata type version of the lab that each task's metadata fits, as a window chose it from the types that
    the station offers: its type, its version, and its JSON Schema, which is for a procedure."""

    body: dict[str, Any]

    @classmethod
    def imaging(cls) -> Self:
        """The built-in Imaging choice for a new instrument."""
        return cls(type_id=IMAGING_TYPE_ID, version=1, body=ImagingMetadata.schema_document())

    @field_validator("body")
    @classmethod
    def _check_body(cls, body: dict[str, Any]) -> dict[str, Any]:
        if MetadataSchema(body).applies_to != "procedure":
            raise ValueError("The metadata schema is not for a procedure.")
        return body


class SampleChoice(FrozenModel):
    """The stable ID and display name selected for this task."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)


OperatorId = Annotated[str, Field(pattern=r"^([abcdefgh][0123456789abcdefghjkmnpqrstvwxyz]{25}|computer:.+)$")]
"""Who asked for an operation: a person's id, or ``computer:<user>`` for a call that names no person, such as a script
on the computer."""


class Operator(FrozenModel):
    """Who asked for an operation: its ``id`` (see :data:`OperatorId`), and the ``name`` that a person reads."""

    id: OperatorId
    name: str = Field(min_length=1)


__all__ = [
    "APPLIES_TO",
    "EDITABLE",
    "IMAGING_TYPE_ID",
    "AppliesTo",
    "ImagingMetadata",
    "LabMetadata",
    "MetadataPath",
    "MetadataSchema",
    "MetadataSchemaChoice",
    "MetadataSchemaRef",
    "Operator",
    "OperatorId",
    "ProcedureMetadata",
    "SampleChoice",
    "SampleMetadata",
    "canonical_json",
    "editable",
    "imaging_schema",
    "save_schema",
    "schema_hash",
]
