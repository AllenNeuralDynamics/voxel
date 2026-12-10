"""Answer types.

Each answer type is a Pydantic type: a typed answer and a flag go through the same TypeAdapter, and rich-toolkit's
`Input` takes it as its validator. A check raises ValueError that says what to give. `fresh` makes a check that needs
other answers: a name not in use."""

from collections.abc import Collection
from pathlib import Path
from typing import Annotated, Any

from pydantic import AfterValidator, TypeAdapter, ValidationError


def _name(text: str) -> str:
    if not text.strip():
        raise ValueError("Give a name")
    return text.strip()


def _folder(text: str) -> str:
    if not Path(text).expanduser().is_absolute():
        raise ValueError("Give a whole path, such as ~/data")
    return text


def _port(text: str) -> str:
    if not text.strip().isdigit() or not 1 <= int(text) <= 65535:
        raise ValueError("Give a port from 1 to 65535")
    return text.strip()


Name = Annotated[str, AfterValidator(_name)]
Folder = Annotated[str, AfterValidator(_folder)]
Port = Annotated[str, AfterValidator(_port)]


def message(error: ValidationError) -> str:
    """The first problem, as the check said it."""
    return error.errors()[0]["msg"].removeprefix("Value error, ")


def validate(kind: Any, text: str) -> str:
    """`text` as `kind`; raises ValidationError."""
    return TypeAdapter(kind).validate_python(text)


def fresh(kind: Any, taken: Collection[str]) -> Any:
    """`kind`, and not in use yet."""

    def unused(value: str) -> str:
        if value in taken:
            raise ValueError(f"{value} is in use already")
        return value

    return Annotated[kind, AfterValidator(unused)]
