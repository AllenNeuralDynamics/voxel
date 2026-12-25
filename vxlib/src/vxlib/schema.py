"""Shared model policies and validation helpers for immutable value schemas, and the model a feed sends as topics."""

import re
import secrets
from collections.abc import Hashable, Iterable, Mapping
from functools import partial
from typing import Annotated, Any, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, GetJsonSchemaHandler, JsonValue
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, ErrorDetails


class FrozenModel(BaseModel):
    """Strict, immutable model with conventional Pydantic serialization."""

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        frozen=True,
    )


class SparseModel(FrozenModel):
    """Frozen model that omits fields whose value is ``None`` when serialized."""

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("exclude_none", True)
        return super().model_dump(**kwargs)

    def model_dump_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("exclude_none", True)
        return super().model_dump_json(**kwargs)


class StreamCursor(FrozenModel):
    """A position in an ordered stream. Sequence numbers increase within each stream."""

    stream_id: str = Field(min_length=1)
    seq: int = Field(ge=0)

    def check_follows(self, earlier: Self) -> None:
        """Raise :class:`ValueError` unless this cursor comes after ``earlier`` in the same stream."""
        if self.stream_id != earlier.stream_id:
            raise ValueError(f"stream {self.stream_id} does not continue stream {earlier.stream_id}")
        if self.seq <= earlier.seq:
            raise ValueError(f"message {self.seq} does not come after message {earlier.seq}")


class TopicModel(BaseModel, frozen=True):
    """Frozen model that a feed sends as topics, each a part that a reader can follow alone. The name of a topic is its
    path in the model: 1 topic for each field, 1 for each key of a mapping field, and 1 for each item of a list of
    TopicModels, such as ``state.profiles.<id>`` or ``visits.3``. A part that is a TopicModel is split again.

    It is strict and immutable, as :class:`FrozenModel` is. ``frozen`` is a class argument, which a type checker
    sees, so a subclass may narrow a field's type; each subclass says ``frozen=True`` too."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    def model_topics(self) -> dict[str, object]:
        """Each topic of this model, with the object that it shows. A topic names a field by its alias, as in the
        model's JSON. A part that is None has no topic. An unchanged part is the same object as before, so 2 results
        compare fast. Raise :class:`ValueError` for a key that is not an identifier, since it becomes part of a topic
        name."""
        topics: dict[str, object] = {}
        for field, info in type(self).model_fields.items():
            name, value = info.alias or field, getattr(self, field)
            if isinstance(value, Mapping):
                parts = {f"{name}.{check_identifier(key, 'Topic key')}": item for key, item in value.items()}
            elif isinstance(value, list | tuple) and value and all(isinstance(item, TopicModel) for item in value):
                parts = {f"{name}.{index}": item for index, item in enumerate(value)}
            else:
                parts = {name: value}
            for path, part in parts.items():
                if isinstance(part, TopicModel):
                    topics |= {f"{path}.{topic}": inner for topic, inner in part.model_topics().items()}
                elif part is not None:
                    topics[path] = part
        return topics

    def model_dump_topic(self, topic: str) -> JsonValue:
        """The value of ``topic`` as JSON, written by the serializers of the model that holds it."""
        name, _, rest = topic.partition(".")
        field = {info.alias or field: field for field, info in type(self).model_fields.items()}[name]
        value = getattr(self, field)
        if isinstance(value, TopicModel):
            return value.model_dump_topic(rest)
        if not rest:
            return self.model_dump(mode="json", by_alias=True, include={field: True})[name]
        key, _, deeper = rest.partition(".")
        item = value[int(key)] if isinstance(value, list | tuple) else value[key]
        if isinstance(item, TopicModel):
            return item.model_dump_topic(deeper)
        return self.model_dump(mode="json", by_alias=True, include={field: {key: True}})[name][key]


class _Key:
    """The type of :data:`Key`. In a JSON Schema the field gets ``"x-key": true``."""

    def __repr__(self) -> str:
        return "Key"

    def __get_pydantic_json_schema__(self, schema: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        return {**handler(schema), "x-key": True}


Key = _Key()
"""Mark the field that identifies each item of an ordered collection: ``id: Annotated[TaskId, Key]``."""


def key_field(model: type[BaseModel]) -> str:
    """The 1 field of ``model`` marked with :data:`Key`. Raise ``TypeError`` when it has none or more than 1."""
    found = [name for name, info in model.model_fields.items() if Key in info.metadata]
    if len(found) != 1:
        raise TypeError(f"{model.__name__} needs exactly 1 field marked Key, found {found or 'none'}")
    return found[0]


_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]+")


def check_identifier(value: str, kind: str) -> str:
    """Return ``value`` if it uses only ASCII letters, digits, ``_`` and ``-``; ``kind`` names it in the error.

    Identifiers appear in URLs, file paths and inside other names, so separators and spaces are excluded.
    """
    if _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{kind} '{value}' may use only letters, digits, '_' and '-'")
    return value


def identifier(kind: str) -> AfterValidator:
    """Annotated metadata applying :func:`check_identifier`, as in ``Annotated[str, identifier("Profile id")]``."""
    return AfterValidator(partial(check_identifier, kind=kind))


_ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
"""Crockford's base32 in lowercase: digits and letters without i, l, o and u, which are easy to misread."""

_ID_START = "abcdefgh"
"""The first character holds the top 3 bits as a letter, so that YAML never reads an id as a number."""

RandomId = Annotated[str, Field(pattern=f"^[{_ID_START}][{_ID_ALPHABET}]{{25}}$")]
"""An id that Voxel makes, such as a computer's or an instrument's: 128 random bits in 26 characters, as unique as a
UUID, and safe in URLs, file names, feed topics and YAML. Make one with :func:`new_id`."""


def new_id() -> str:
    """A new :data:`RandomId`."""
    value = secrets.randbits(128)
    rest = "".join(_ID_ALPHABET[(value >> shift) & 31] for shift in range(120, -1, -5))
    return _ID_START[value >> 125] + rest


def error_message(error: ErrorDetails) -> str:
    """The message of 1 pydantic error, with a missing tag of a tagged union said plainly, and the message of a
    validator's ``ValueError`` as it is written, without pydantic's "Value error, " in front.

    Pydantic's own message for a missing tag names only the field, such as "Unable to extract tag using
    discriminator 'kind'".
    """
    if error["type"] == "union_tag_not_found":
        return f"Write {error.get('ctx', {}).get('discriminator', 'the tag')}: it picks 1 of the choices here"
    if error["type"] == "value_error" and (cause := error.get("ctx", {}).get("error")) is not None:
        return str(cause)
    return error["msg"]


def repeated[T: Hashable](values: Iterable[T]) -> list[T]:
    """Return each value that appears more than once, in the order it first repeats."""
    seen: set[T] = set()
    found: dict[T, None] = {}
    for value in values:
        if value in seen:
            found[value] = None
        seen.add(value)
    return list(found)


def _check_unique[T: Hashable](values: list[T]) -> list[T]:
    if duplicates := repeated(values):
        raise ValueError(f"Each item must appear once ({', '.join(map(str, duplicates))} repeats)")
    return values


type UniqueList[T] = Annotated[list[T], AfterValidator(_check_unique)]
"""A list where each item appears 1 time."""


def duplicate_keys[K: Hashable](scopes: Mapping[str, Iterable[K]]) -> dict[K, list[str]]:
    """Return each key that appears more than once across ``scopes``, with the scopes that hold it.

    Scopes are named iterables of keys, so mappings can be passed as they are. Scope names keep input order.
    """
    found: dict[K, list[str]] = {}
    for scope, keys in scopes.items():
        for key in keys:
            found.setdefault(key, []).append(scope)
    return {key: names for key, names in found.items() if len(names) > 1}


__all__ = [
    "FrozenModel",
    "Key",
    "RandomId",
    "SparseModel",
    "StreamCursor",
    "TopicModel",
    "UniqueList",
    "check_identifier",
    "duplicate_keys",
    "error_message",
    "identifier",
    "key_field",
    "new_id",
    "repeated",
]
