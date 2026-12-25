"""Issues: what is wrong, each with a stable code, a level, a message, and the place in the data that it is about.

A :class:`Problem` is wrong in a setup's data. Its :class:`Level` says what it refuses: a fatal problem refuses
everything, such as loading the setup; an error refuses the next step, such as an edit or a start; a warning is
reported and refuses nothing. An :class:`Alert` is wrong in a running system now, and ends by itself when the state
changes back. A :class:`Failure` is what stopped a piece of work, such as a job, and stays in its record.

Each code is a member of an :class:`IssueCode` enum, declared once with its explanation. The only codes made
elsewhere are those of pydantic's own error types, which :meth:`Problems.from_validation` names ``validation.<type>``.

A check collects problems and returns them, or raises its errors as 1 pydantic ``ValidationError`` from a validator.
The 2 forms convert into each other: :meth:`Problems.raise_if_any` and :meth:`Problems.from_validation`.

An error stays data until a person reads it. Code that adds what it was doing raises a new error ``from`` the one it
caught, and does not paste that error's text into its own. An error that crosses a process, such as from a worker, goes
as its :func:`error_chain` and is raised again on the other side as a :class:`RemoteError`, with the traceback
from there as a note. :meth:`Issue.from_error` turns an error into an issue: the caller's words as ``msg``, the chain
as ``cause`` and the traceback as ``detail``. Only the places that show issues, such as a window or the command line,
make the chain into text, with :func:`describe_chain`.

A :class:`RequestError` is a failure of a request that a person can act on; a built-in error, such as a
``TypeError``, means a bug in the code that called. Each carries its problems, each with a code. A place that raises
gives 1 message, which gets the base code of the error's class, or its own code when that says more, such as
``user.not_found``; or it gives a list of problems. The error's text is the messages of its problems.
"""

import traceback
from collections.abc import Collection, Iterable, Iterator, Sequence
from datetime import datetime
from enum import IntEnum, StrEnum, unique
from typing import Any, ClassVar, LiteralString, Protocol, Self, cast, overload

from pydantic import BaseModel, ConfigDict, GetCoreSchemaHandler, GetJsonSchemaHandler, ValidationError
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, InitErrorDetails, PydanticCustomError, core_schema

from vxlib.schema import error_message

type KeyPath = tuple[str | int, ...]
"""The keys that lead to a value in nested data, such as ``("servers", 0, "ports", "http")``."""


class Level(IntEnum):
    """What an issue refuses, ordered: a higher level refuses more. It is saved and sent as its name in lowercase,
    such as ``"error"``; the numbers only order the levels in code, with room to add one between or below."""

    WARNING = 10
    ERROR = 20
    FATAL = 30

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_plain_validator_function(
            cls._parse, serialization=core_schema.plain_serializer_function_ser_schema(lambda level: level.name.lower())
        )

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        return {"type": "string", "enum": [level.name.lower() for level in cls]}

    @classmethod
    def _parse(cls, value: object) -> "Level":
        if isinstance(value, cls):
            return value
        if isinstance(value, str) and value.upper() in cls.__members__:
            return cls[value.upper()]
        raise ValueError(f"A level is one of {', '.join(level.name.lower() for level in cls)}, not {value!r}")


class IssueCode(StrEnum):
    """The code of an issue, with what it means. A member's value is the code that issues carry, such as
    ``rig.optics.node_unknown``; ``explanation`` says what the issue means and, where it helps, what to do. A
    ``retired`` code is no longer issued, but saved records may still hold it. Each enum of codes covers 1 area, which
    its docstring describes. A code that repeats within an enum raises ``ValueError`` when the enum is defined.

    Pydantic's own error types are not declared in an enum. :meth:`Problems.from_validation` gives each the code
    ``validation.<type>``, such as ``validation.extra_forbidden``, and the place of the issue says which file or edit
    did not validate."""

    explanation: str
    retired: bool

    def __new__(cls, code: str, explanation: str, retired: bool = False) -> Self:
        member = str.__new__(cls, code)
        member._value_ = code
        member.explanation = explanation
        member.retired = retired
        return member

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        unique(cls)


class ErrorInfo(BaseModel, frozen=True):
    """1 error as data, so that it can cross a process: the name of its type and its text, which can be empty."""

    type: str
    message: str


class RemoteError(Exception):
    """An error raised in another process, such as a worker, raised again here. ``chain`` is its
    :func:`error_chain` there, and its text is that chain's :func:`describe_chain`. The side that raises it adds the
    traceback from there as a note (``add_note``), so that Python prints it with the traceback here."""

    def __init__(self, chain: tuple[ErrorInfo, ...]) -> None:
        super().__init__(chain)
        self.chain = chain

    def __str__(self) -> str:
        return describe_chain(self.chain)


def error_causes(error: BaseException) -> Iterator[BaseException]:
    """``error`` and each error that it came from, outermost first, by Python's own rule for tracebacks: the error it
    was raised ``from``, else the error being handled when it was raised, unless ``from None`` hides that one. A cause
    that repeats ends the walk."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)


def error_chain(error: BaseException) -> tuple[ErrorInfo, ...]:
    """The :func:`error_causes` of ``error`` as data. A :class:`RemoteError` gives its chain from the other process.
    The text of a group names each of its errors, where Python's own text only counts them."""
    chain: list[ErrorInfo] = []
    for current in error_causes(error):
        if isinstance(current, RemoteError):
            chain.extend(current.chain)
            continue
        message = str(current)
        if isinstance(current, BaseExceptionGroup):
            message = f"{current.message}: " + " | ".join(describe_error(member) for member in current.exceptions)
        chain.append(ErrorInfo(type=type(current).__name__, message=message))
    return tuple(chain)


def describe_chain(chain: tuple[ErrorInfo, ...]) -> str:
    """The line that a person reads for a chain: ``Type: text`` for each error, or only ``Type`` for an error without
    text, joined with ``: ``, such as ``ConnectionError: no answer on COM3: TimeoutError``."""
    return ": ".join(f"{part.type}: {part.message}" if part.message else part.type for part in chain)


def describe_error(error: BaseException) -> str:
    """The line that a person reads for ``error`` and its causes: the :func:`describe_chain` of its chain."""
    return describe_chain(error_chain(error))


class Issue(BaseModel, frozen=True):
    """Something that is wrong. ``code`` names its kind, ``level`` says how bad it is, and ``loc`` is where it
    belongs: the value at fault in a file, the entry of the thing involved, such as a device that does not answer, or
    empty when it is about nothing in the data. ``cause`` is the chain of the error behind it, if an error is, outermost
    first; ``msg`` says what is wrong in words and leaves the cause out. ``detail`` holds more for a person who looks
    closer, such as the traceback of a driver that failed."""

    code: str
    level: Level
    msg: str
    loc: KeyPath = ()
    cause: tuple[ErrorInfo, ...] = ()
    detail: str | None = None

    @classmethod
    def from_error(
        cls, error: BaseException, *, code: IssueCode, msg: str, loc: KeyPath = (), level: Level = Level.ERROR
    ) -> Self:
        """The issue that ``error`` describes: ``msg`` says in the caller's words what failed, ``cause`` is the
        error's whole chain, and ``detail`` its traceback, with the other process's traceback in it as a note."""
        detail = "".join(traceback.format_exception(error))
        return cls(code=code, level=level, msg=msg, loc=loc, cause=error_chain(error), detail=detail)


class Problem(Issue, frozen=True):
    """Something wrong in a setup's data, an error by default. A check gives ``loc`` from the object it checks; each
    parent check puts its own key in front, with :meth:`Problems.under`."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    level: Level = Level.ERROR

    @classmethod
    def not_configured(cls, label: str, name: str, *, code: IssueCode, loc: KeyPath) -> Self:
        """The problem of a name that the setup does not define."""
        return cls(code=code, msg=f"{label} '{name}' is not configured.", loc=loc)


class Alert(Issue, frozen=True):
    """Something wrong in a running system now. It became true at ``since``, and it ends by itself when the state
    changes back. Its code and ``loc`` stay the same while it lasts."""

    since: datetime


class Failure(Issue, frozen=True):
    """What stopped a piece of work, such as a job or 1 part of it. It is always an error, and it stays in
    the record of the work."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    level: Level = Level.ERROR


class Invalid(Protocol):
    """Data that did not validate, as pydantic's ``ValidationError`` or FastAPI's ``RequestValidationError`` gives it:
    1 entry for each value."""

    def errors(self) -> Sequence[Any]: ...


class Problems(list[Problem]):
    """The problems that 1 check found."""

    @classmethod
    def from_validation(cls, error: Invalid, *loc: str | int) -> Self:
        """The problems of data that did not validate, under ``loc``. An error raised with an issue code keeps it; one
        of pydantic's own types, which has no dot, is named ``validation.<type>``. A validator's error gives its text
        as the message and the errors behind it as the cause, such as the ``ImportError`` behind a class that cannot
        load."""
        return cls(
            Problem(
                code=found["type"] if "." in found["type"] else f"validation.{found['type']}",
                msg=error_message(found),
                loc=(*loc, *found["loc"]),
                cause=_validation_cause(found.get("ctx", {})),
                detail=found.get("ctx", {}).get("detail"),
            )
            for found in error.errors()
        )

    @classmethod
    def assignments(
        cls,
        *,
        expected: Collection[str],
        assigned: Collection[str],
        missing: IssueCode,
        unexpected: IssueCode,
        label: str,
    ) -> Self:
        """1 ``missing`` problem for each key that is missing from ``assigned``, and 1 ``unexpected`` problem for each
        that is not in ``expected``. The place of each is its key."""
        found = cls()
        for key in sorted(set(expected) - set(assigned)):
            found.add(missing, f"No {label} for '{key}'.", key)
        for key in sorted(set(assigned) - set(expected)):
            found.add(unexpected, f"'{key}' takes no {label}.", key)
        return found

    def add(self, code: IssueCode, msg: str, *loc: str | int, level: Level = Level.ERROR) -> None:
        """Add 1 problem at ``loc``. A problem that an error is behind is made with :meth:`Issue.from_error`."""
        self.append(Problem(code=code, msg=msg, loc=loc, level=level))

    def errors(self) -> Self:
        """The problems that refuse something: the fatal ones and the errors, without the warnings."""
        return type(self)(found for found in self if found.level >= Level.ERROR)

    def fatal(self) -> Self:
        """The problems that refuse everything."""
        return type(self)(found for found in self if found.level is Level.FATAL)

    def as_fatal(self) -> Self:
        """These problems, each error made fatal: for a check whose every error refuses everything. Warnings stay."""
        return type(self)(
            found.model_copy(update={"level": Level.FATAL}) if found.level is Level.ERROR else found for found in self
        )

    def under(self, *keys: str | int) -> Self:
        """These problems, with ``keys`` in front of each place."""
        return type(self)(found.model_copy(update={"loc": (*keys, *found.loc)}) for found in self)

    def codes(self) -> list[str]:
        """The code of each problem."""
        return [found.code for found in self]

    def raise_if_any(self, title: str) -> None:
        """Raise the errors among these problems as 1 ``ValidationError`` titled ``title``, each with its code, place,
        cause and detail; warnings refuse nothing, so they are not raised. A pydantic validator calls this, so that data
        that does not validate reports every error at once."""
        errors = self.errors()
        if not errors:
            return
        details = [
            InitErrorDetails(
                type=PydanticCustomError(
                    cast("LiteralString", found.code),
                    "{msg}",
                    {"msg": found.msg, "cause": found.cause, "detail": found.detail},
                ),
                loc=found.loc,
                input=None,
            )
            for found in errors
        ]
        raise ValidationError.from_exception_data(title, details)

    def __str__(self) -> str:
        return " ".join(found.msg for found in self)


def _validation_cause(context: dict[str, Any]) -> tuple[ErrorInfo, ...]:
    """The cause of 1 pydantic error: the chain that :meth:`Problems.raise_if_any` put in, else the errors behind a
    validator's error, whose own text is the message."""
    if isinstance(found := context.get("error"), BaseException):
        return error_chain(found)[1:]
    return context.get("cause", ())


class RequestIssueCode(IssueCode):
    """The base codes of the errors that a person can act on, 1 for each kind of refusal, and the code of a request
    that failed for a reason the program did not expect."""

    REJECTED = "request.rejected", "The request is not valid, and nothing changed."
    NOT_FOUND = "request.not_found", "The request names something that does not exist, and nothing changed."
    STALE = "request.stale", "The request was made against a version that has changed since. Look at it again."
    BUSY = "request.busy", "The request is valid, but it cannot run now. Try again when the work in the way ends."
    NOT_READY = "request.not_ready", "What the request needs is not ready: it did not start or is not set up."
    FAILED = "request.failed", "The request failed for a reason the program did not expect. The log has the details."


class RequestError(Exception):
    """A failure that a person can act on: the request or the setup is wrong, not the program. ``problems`` says what
    is wrong; a message given alone becomes 1 problem with the class's base ``code``, or with the ``code`` and ``loc``
    given."""

    code: ClassVar[IssueCode]

    @overload
    def __init__(self, msg: str, /, *, code: IssueCode | None = None, loc: KeyPath = ()) -> None: ...

    @overload
    def __init__(self, problems: Iterable[Problem], /) -> None: ...

    def __init__(self, given: str | Iterable[Problem], /, *, code: IssueCode | None = None, loc: KeyPath = ()) -> None:
        if isinstance(given, str):
            given = [Problem(code=code or self.code, msg=given, loc=loc)]
        self.problems = Problems(given)
        super().__init__(str(self.problems))


class RejectedError(RequestError):
    """The request is not valid, and nothing changed."""

    code = RequestIssueCode.REJECTED


class NotFoundError(RejectedError):
    """The request names something that does not exist, such as a row or a file, and nothing changed."""

    code = RequestIssueCode.NOT_FOUND


class StaleError(RejectedError):
    """The request was made against a version that has changed since, and nothing changed."""

    code = RequestIssueCode.STALE


class BusyError(RequestError):
    """The request is valid, but it cannot run now: other work holds what it needs, or the system is in another
    phase."""

    code = RequestIssueCode.BUSY


class RecordsError(RuntimeError):
    """A failure of the records."""


__all__ = [
    "Alert",
    "BusyError",
    "ErrorInfo",
    "Failure",
    "Invalid",
    "Issue",
    "IssueCode",
    "KeyPath",
    "Level",
    "NotFoundError",
    "Problem",
    "Problems",
    "RecordsError",
    "RejectedError",
    "RemoteError",
    "RequestError",
    "RequestIssueCode",
    "StaleError",
    "describe_chain",
    "describe_error",
    "error_causes",
    "error_chain",
]
