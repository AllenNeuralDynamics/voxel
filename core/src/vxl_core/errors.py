"""The failures that a person can act on. A built-in error, such as a ``TypeError``, means a bug in the code that
called.

Each error carries its problems, each with a code. A place that raises gives 1 message, which gets the base code of
the error's class, or its own code when that says more, such as ``profile.not_found``; or it gives a list of problems.
The error's text is the messages of its problems."""

from collections.abc import Iterable
from pathlib import Path
from typing import ClassVar, overload

from vxlib.issues import Failure, IssueCode, KeyPath, Problem, Problems


class RequestIssueCode(IssueCode):
    """The base codes of the errors that a person can act on, 1 for each kind of refusal, and the code of a request
    that failed for a reason the program did not expect."""

    REJECTED = "request.rejected", "The request is not valid, and nothing changed."
    NOT_FOUND = "request.not_found", "The request names something that does not exist, and nothing changed."
    STALE = "request.stale", "The request was made against a version that has changed since. Look at it again."
    BUSY = "request.busy", "The request is valid, but it cannot run now. Try again when the work in the way ends."
    NOT_READY = "request.not_ready", "The instrument or this computer is not ready: it did not start or is not set up."
    FAILED = "request.failed", "The request failed for a reason the program did not expect. The log has the details."


class VoxelError(Exception):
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


class StartupError(VoxelError):
    """An instrument did not start. ``problems`` lists every problem, each at its place."""

    code = RequestIssueCode.NOT_READY


class RejectedError(VoxelError):
    """The request is not valid, and nothing changed."""

    code = RequestIssueCode.REJECTED


class NotFoundError(RejectedError):
    """The request names something that does not exist, such as a task or a profile, and nothing changed."""

    code = RequestIssueCode.NOT_FOUND


class StaleError(RejectedError):
    """The request was made against a version that has changed since, and nothing changed."""

    code = RequestIssueCode.STALE


class BusyError(VoxelError):
    """The request is valid, but it cannot run now: an activity holds what it needs, or the station is in another
    phase."""

    code = RequestIssueCode.BUSY


class NotSetUpError(VoxelError):
    """This computer has no ``voxel.yaml``: ``vxl setup`` writes it."""

    code = RequestIssueCode.NOT_READY
    HINT = "Run vxl setup to set up this computer"

    def __init__(self, home: Path) -> None:
        super().__init__(f"No voxel.yaml in {home}. {self.HINT}.")
        self.home = home


class RecordsError(RuntimeError):
    """A failure of the records."""


class AcquisitionNotFoundError(RecordsError, LookupError):
    """No acquisition has the given id."""


class CaptureError(Exception):
    """An error of an acquisition that knows its own failure: its code, and the device it is about."""

    def __init__(self, failure: Failure) -> None:
        super().__init__(failure.msg)
        self.failure = failure


__all__ = [
    "AcquisitionNotFoundError",
    "BusyError",
    "CaptureError",
    "NotFoundError",
    "NotSetUpError",
    "RecordsError",
    "RejectedError",
    "RequestIssueCode",
    "StaleError",
    "StartupError",
    "VoxelError",
]
