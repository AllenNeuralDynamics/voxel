"""Fixed HTTP endpoints for an instrument. Its declarations define the available queries and commands."""

from collections.abc import Mapping
from typing import Annotated, Any, ClassVar, Protocol, get_type_hints

from fastapi import APIRouter, Body, Depends, Request, Response
from pydantic import ConfigDict, JsonValue, RootModel
from pydantic_core import to_jsonable_python
from starlette.responses import JSONResponse
from vxlib.domain.metadata import Operator
from vxlib.issues import ErrorInfo, NotFoundError, Problem, RejectedError, RequestIssueCode

from vxl_app.api.operations import find_operator
from vxl_app.api.problems import PROBLEM_RESPONSES


class InstrumentOperations(Protocol):
    """The HTTP contract is available on a Hub without installing instrument or device packages."""

    operations: ClassVar[Mapping[str, Any]]

    @property
    def view(self) -> Any: ...
    @property
    def interface(self) -> Any: ...
    async def execute(self, operation: str, args: Mapping[str, Any]) -> Any: ...
    async def set_device_properties(self, device_id: str, properties: Mapping[str, Any]) -> Any: ...
    async def execute_device_command(self, device_id: str, command: str, *, kwargs: Mapping[str, Any]) -> Any: ...


def get_instrument(request: Request) -> InstrumentOperations:
    """Station lends the instrument for this request. Standalone hosts can override this dependency."""
    return request.state.instrument


type ServedInstrument = Annotated[InstrumentOperations, Depends(get_instrument)]


class Arguments(RootModel[dict[str, JsonValue]]):
    """Named arguments. Both the query string and request body contain one JSON object."""

    model_config = ConfigDict(allow_inf_nan=False)


type CommandBody = Annotated[Arguments, Body(default_factory=lambda: Arguments({}))]


router = APIRouter(responses=PROBLEM_RESPONSES, redirect_slashes=False)
_NO_RESULT: dict[int | str, dict[str, Any]] = {204: {"description": "Operation completed without a result."}}


def _operator_fields(instrument: InstrumentOperations, name: str) -> list[str]:
    hints = get_type_hints(getattr(type(instrument), name))
    return [key for key, hint in hints.items() if key != "return" and hint is Operator]


@router.get("", operation_id="instruments.view")
async def view(instrument: ServedInstrument) -> Any:
    """The current instrument view, including saved state and devices."""
    return instrument.view.value


@router.get("/interface", operation_id="instruments.interface")
async def interface(instrument: ServedInstrument) -> dict[str, Any]:
    """Describe the instrument's declared operations, omitting arguments supplied by the server."""
    description = instrument.interface.model_dump(mode="json")
    for name, operation in description["operations"].items():
        params = operation["params"]
        for field in _operator_fields(instrument, name):
            params["properties"].pop(field, None)
            if field in params.get("required", []):
                params["required"].remove(field)
    return description


def _check(operations: Mapping[str, Any], name: str, *, query: bool) -> None:
    operation = operations.get(name)
    if operation is None or (operation.intent == "query") != query:
        kind = "query" if query else "command"
        raise NotFoundError(f"No {kind} '{name}'.")


def _answer(value: object) -> Response:
    return Response(status_code=204) if value is None else JSONResponse(to_jsonable_python(value))


async def _execute(instrument: InstrumentOperations, request: Request, name: str, args: Arguments) -> Response:
    _check(instrument.operations, name, query=request.method == "GET")
    for field in _operator_fields(instrument, name):
        args.root[field] = find_operator(request).model_dump(mode="json")
    return _answer(await instrument.execute(name, args.root))


@router.get("/queries/{name}", operation_id="instruments.query", response_model=Any, responses=_NO_RESULT)
async def query(instrument: ServedInstrument, request: Request, name: str, args: str = "{}") -> Response:
    """Run a declared query with optional JSON-encoded arguments."""
    return await _execute(instrument, request, name, Arguments.model_validate_json(args))


@router.post("/commands/{name}", operation_id="instruments.command", response_model=Any, responses=_NO_RESULT)
async def command(instrument: ServedInstrument, request: Request, name: str, args: CommandBody) -> Response:
    """Run a declared command, including edits and failsafes."""
    return await _execute(instrument, request, name, args)


@router.get("/devices/{device_id}", operation_id="devices.get")
async def device(instrument: ServedInstrument, device_id: str) -> Any:
    return _device(instrument, device_id)


def _device(instrument: InstrumentOperations, device_id: str) -> Any:
    found = instrument.view.value.devices.get(device_id)
    if found is None:
        raise NotFoundError(f"No device '{device_id}'.")
    return found


def _refusal(device_id: str, name: str, error: tuple[ErrorInfo, ...]) -> Problem:
    return Problem(code=RequestIssueCode.REJECTED, msg=f"'{device_id}' refused '{name}'.", loc=(name,), cause=error)


@router.patch("/devices/{device_id}", operation_id="devices.update")
async def update_device(instrument: ServedInstrument, device_id: str, properties: Arguments) -> Any:
    _device(instrument, device_id)
    results = await instrument.set_device_properties(device_id, properties.root)
    if not results.is_ok:
        raise RejectedError(
            [_refusal(device_id, name, r.error) for name, r in results.results.items() if r.error is not None]
        )
    return results


async def _execute_device(
    instrument: InstrumentOperations, device_id: str, name: str, args: Arguments, *, query: bool
) -> Response:
    target = _device(instrument, device_id)
    _check(target.interface.operations, name, query=query)
    result = await instrument.execute_device_command(device_id, name, kwargs=args.root)
    if result.error is not None:
        raise RejectedError([_refusal(device_id, name, result.error)])
    return _answer(result.unwrap())


@router.get(
    "/devices/{device_id}/queries/{name}", operation_id="devices.query", response_model=Any, responses=_NO_RESULT
)
async def device_query(instrument: ServedInstrument, device_id: str, name: str, args: str = "{}") -> Response:
    return await _execute_device(instrument, device_id, name, Arguments.model_validate_json(args), query=True)


@router.post(
    "/devices/{device_id}/commands/{name}", operation_id="devices.command", response_model=Any, responses=_NO_RESULT
)
async def device_command(instrument: ServedInstrument, device_id: str, name: str, args: CommandBody) -> Response:
    return await _execute_device(instrument, device_id, name, args, query=False)
