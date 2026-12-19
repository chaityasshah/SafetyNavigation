"""Consistent API errors with no request values or provider details."""

from http import HTTPStatus

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from safetynavigation.api.schemas import ErrorDetail, ErrorField, ErrorResponse


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retry: bool = False):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.retry = retry


def error_response(status, code, message, *, fields=(), headers=None):
    payload = ErrorResponse(error=ErrorDetail(code=code, message=message, fields=list(fields)))
    return JSONResponse(
        status_code=status,
        content=payload.model_dump(mode="json"),
        headers={**(headers or {}), "Cache-Control": "no-store"},
    )


def install_handlers(app: FastAPI):
    @app.exception_handler(APIError)
    async def application_error(_, exc):
        headers = {"Retry-After": "1"} if exc.retry else None
        return error_response(exc.status, exc.code, exc.message, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_, exc):
        allowed = {
            "area_id",
            "origin",
            "destination",
            "scenario",
            "departure",
            "preference",
            "max_detour_pct",
        }
        fields = []
        for item in exc.errors():
            loc = item.get("loc", ())
            key = loc[1] if len(loc) > 1 and loc[1] in allowed else "request"
            if key in {"origin", "destination"} and len(loc) > 2 and loc[2] in (0, 1):
                key += ".longitude" if loc[2] == 0 else ".latitude"
            fields.append(ErrorField(field=key, code=item["type"]))
        keys = {item.field.split(".")[0] for item in fields}
        code = "invalid_request"
        if keys & {"origin", "destination"}:
            code = "invalid_coordinates"
        elif keys & {"max_detour_pct", "preference"}:
            code = "invalid_routing_parameters"
        return error_response(422, code, "Check the request fields.", fields=fields)

    @app.exception_handler(HTTPException)
    async def standard_error(_, exc):
        try:
            message = HTTPStatus(exc.status_code).phrase
        except ValueError:
            message = "Request failed"
        return error_response(exc.status_code, "http_error", message, headers=exc.headers)
