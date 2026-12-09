"""The codes of the failures that acquisition records keep."""

from vxlib.issues import IssueCode


class AcquisitionIssueCode(IssueCode):
    """Why an acquisition or one of its visits failed. Each stays in the acquisition's record."""

    ACQUISITION_FRAMES_MISSING = (
        "acquisition.frames_missing",
        "A visit ended with planned frames that never arrived. Frames recorded as dropped do not count.",
    )
    ACQUISITION_VISIT_FAILED = (
        "acquisition.visit_failed",
        "An error ended the visit. A capture error keeps its own code.",
    )
    ACQUISITION_FAILED = "acquisition.failed", "An error ended the acquisition. A capture error keeps its own code."
    ACQUISITION_INTERRUPTED = (
        "acquisition.interrupted",
        "The station stopped while the acquisition ran, so it has no recorded end.",
    )


__all__ = ["AcquisitionIssueCode"]
