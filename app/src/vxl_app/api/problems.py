"""How every app answers a request that failed: 1 status table for the kinds of errors, and each failure as a
:class:`ProblemDetails` (RFC 9457 problem details). The form is the same in every app: ``type`` ``about:blank``
because the status says the kind of failure, and the issues in ``errors``, each with the code that says exactly what
is wrong. A window acts on the codes, never on the text."""

from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import Any, Self

from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from vxlib.issues import (
    BusyError,
    Issue,
    IssueCode,
    NotFoundError,
    Problem,
    Problems,
    RejectedError,
    RequestError,
    RequestIssueCode,
    StaleError,
    error_chain,
)

from vxl_app.settings import NotSetUpError


class ProblemDetails(BaseModel):
    """An RFC 9457 answer for a request that failed. ``errors`` holds its issues, each with its code; ``detail`` is
    their messages, for a person who reads the answer itself."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str
    instance: str
    errors: list[Issue]

    @classmethod
    def from_issues(cls, status: int, issues: Sequence[Issue], instance: str) -> Self:
        """The answer with ``status`` for ``issues``."""
        detail = " ".join(issue.msg for issue in issues)
        return cls(title=HTTPStatus(status).phrase, status=status, detail=detail, instance=instance, errors=[*issues])

    @classmethod
    def of(cls, error: Exception, instance: str) -> Self:
        """The answer for ``error``, with its status from :data:`ERROR_STATUSES`. A :class:`RequestError` gives its
        problems, each with the chain behind the error as its cause when it has none of its own. Data that does not
        validate gives a problem for each value, and any other refusal 1 issue with its own text. An error of the
        program gives its chain, and its traceback stays in the server's log."""
        if isinstance(error, HTTPException):
            status = error.status_code
        else:
            found = (status for kind, status in ERROR_STATUSES.items() if isinstance(error, kind))
            status = next(found, HTTPStatus.INTERNAL_SERVER_ERROR)
        return cls.from_issues(status, _issues(error, status), instance)

    @classmethod
    def unreachable(cls, code: IssueCode, msg: str, instance: str, cause: BaseException) -> Self:
        """The ``502`` answer when the server that should answer does not: ``msg`` says which, and ``cause`` is the
        error."""
        problem = Problem(code=code, msg=msg, cause=error_chain(cause))
        return cls.from_issues(HTTPStatus.BAD_GATEWAY, [problem], instance)

    def response(self, headers: Mapping[str, str] | None = None) -> JSONResponse:
        """This answer as an HTTP response, with ``headers`` when given."""
        content = self.model_dump(mode="json", exclude_none=True)
        return JSONResponse(content, status_code=self.status, headers=headers, media_type="application/problem+json")


ERROR_STATUSES: dict[type[Exception], HTTPStatus] = {
    NotFoundError: HTTPStatus.NOT_FOUND,
    StaleError: HTTPStatus.CONFLICT,
    RejectedError: HTTPStatus.UNPROCESSABLE_ENTITY,
    BusyError: HTTPStatus.CONFLICT,
    NotSetUpError: HTTPStatus.CONFLICT,
    ValidationError: HTTPStatus.UNPROCESSABLE_ENTITY,
    RequestValidationError: HTTPStatus.UNPROCESSABLE_ENTITY,
}
"""The status of each kind of error, for every app. The first kind that matches wins, so a subclass comes first. An
HTTP error keeps its own status, and any other error is a ``500``. A program adds the kinds of a library that only it
uses: the station adds the busy error of rigup and the start error of the instrument core."""

_STATUS_CODES: Mapping[int, RequestIssueCode] = {
    HTTPStatus.NOT_FOUND: RequestIssueCode.NOT_FOUND,
    HTTPStatus.CONFLICT: RequestIssueCode.BUSY,
}
"""The code of the 1 issue of a refusal that carries none, such as an HTTP error, by its status; any other refusal
is ``request.rejected``."""


PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {status: {"model": ProblemDetails} for status in (404, 409, 422)}
"""The problem answers of a route, for the API page."""


def answer_failures(app: Starlette) -> None:
    """Make ``app`` answer each failure with :meth:`ProblemDetails.of`."""

    async def answer(request: Request, error: Exception) -> JSONResponse:
        headers = error.headers if isinstance(error, HTTPException) else None
        return ProblemDetails.of(error, request.url.path).response(headers)

    for failure in (*ERROR_STATUSES, HTTPException, Exception):
        app.add_exception_handler(failure, answer)


def _issues(error: Exception, status: int) -> list[Issue]:
    if isinstance(error, RequestError):  # `raise ... from` sets the cause after the problems are made: add it here
        behind = error_chain(error)[1:]
        return [issue if issue.cause else issue.model_copy(update={"cause": behind}) for issue in error.problems]
    if isinstance(error, ValidationError | RequestValidationError):
        return [*Problems.from_validation(error)]
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return [Problem(code=RequestIssueCode.FAILED, msg="The request failed.", cause=error_chain(error))]
    said: object = error.detail if isinstance(error, HTTPException) else error  # FastAPI's detail takes any value
    return [Problem(code=_STATUS_CODES.get(status, RequestIssueCode.REJECTED), msg=str(said))]


__all__ = ["ERROR_STATUSES", "PROBLEM_RESPONSES", "ProblemDetails", "answer_failures"]
