"""The failures of an instrument and of its records. The failures of a request, and their base
:class:`~vxlib.issues.RequestError`, are in :mod:`vxlib.issues`."""

from vxlib.domain.acquisition import AcquisitionNotFoundError
from vxlib.issues import Failure, RecordsError, RequestError, RequestIssueCode


class StartupError(RequestError):
    """An instrument did not start. ``problems`` lists every problem, each at its place."""

    code = RequestIssueCode.NOT_READY


class CaptureError(Exception):
    """An error of an acquisition that knows its own failure: its code, and the device it is about."""

    def __init__(self, failure: Failure) -> None:
        super().__init__(failure.msg)
        self.failure = failure


__all__ = [
    "AcquisitionNotFoundError",
    "CaptureError",
    "RecordsError",
    "StartupError",
]
