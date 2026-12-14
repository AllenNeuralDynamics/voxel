"""A failed request answers with its issues, each with its code and the chain of the error behind it."""

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route
from vxl_core.errors import RejectedError

from vxl.web.listener import Listener
from vxl.web.problems import ProblemDetails

from .support import call


async def _fails(_request: Request) -> None:
    error = ValueError("power 120 mW is above the max 100 mW")
    error.__cause__ = TimeoutError()  # as `raise ... from` leaves it
    raise error


async def _refuses(_request: Request) -> None:
    refusal = RejectedError("The change does not fit the lab's records.")
    refusal.__cause__ = LookupError("UNIQUE constraint failed: projects.name")
    raise refusal


async def test_a_failed_request_answers_with_what_failed_and_its_cause() -> None:
    app = Starlette(routes=[Route("/fails", _fails), Route("/refuses", _refuses)])
    ProblemDetails.install(app)

    async with Listener(app) as listener:
        url = f"http://127.0.0.1:{listener.port}"
        failed = await call(url, "GET", "/fails")
        refused = await call(url, "GET", "/refuses")

    assert (failed[0], failed[2]["type"], failed[2]["detail"]) == (500, "about:blank", "The request failed.")
    assert [(issue["code"], issue["cause"]) for issue in failed[2]["errors"]] == [
        (
            "request.failed",
            [
                {"type": "ValueError", "message": "power 120 mW is above the max 100 mW"},
                {"type": "TimeoutError", "message": ""},
            ],
        )
    ]
    assert (refused[0], refused[2]["detail"]) == (422, "The change does not fit the lab's records.")
    assert [(issue["code"], issue["cause"]) for issue in refused[2]["errors"]] == [
        ("request.rejected", [{"type": "LookupError", "message": "UNIQUE constraint failed: projects.name"}])
    ]
