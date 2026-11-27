"""RFC 9457 problem details: one exception type, and the handlers that render it."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match, Route

from app.models import PROBLEM_BASE, FieldError, Problem

PROBLEM_JSON = "application/problem+json"


class ApiProblem(Exception):
    def __init__(
        self,
        status: int,
        slug: str,
        title: str,
        detail: str | None = None,
        errors: list[FieldError] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail or title)
        self.status = status
        self.problem = Problem.model_validate(
            {"type": PROBLEM_BASE + slug, "title": title, "status": status, "detail": detail, "errors": errors}
        )
        self.headers = headers or {}


# RFC 6750 section 3: the WWW-Authenticate challenge sent with 401 and 403.
def _challenge(params: str = "") -> dict[str, str]:
    return {"WWW-Authenticate": f'Bearer realm="contacts"{params}'}


def missing_token() -> ApiProblem:
    # No credentials at all: RFC 6750 says the challenge should not carry an error code.
    return ApiProblem(401, "unauthorized", "Unauthorized", "A bearer token is required.", headers=_challenge())


def invalid_token(detail: str) -> ApiProblem:
    return ApiProblem(
        401, "unauthorized", "Unauthorized", detail,
        headers=_challenge(f', error="invalid_token", error_description="{detail}"'),
    )  # fmt: skip


def insufficient_scope(scope: str) -> ApiProblem:
    return ApiProblem(
        403, "forbidden", "Forbidden", f"This operation needs the {scope} scope.",
        headers=_challenge(f', error="insufficient_scope", scope="{scope}"'),
    )  # fmt: skip


def not_found(detail: str) -> ApiProblem:
    return ApiProblem(404, "not-found", "Not found", detail)


def conflict(detail: str) -> ApiProblem:
    return ApiProblem(409, "conflict", "Conflict", detail)


def validation(errors: list[FieldError]) -> ApiProblem:
    return ApiProblem(422, "validation-error", "Validation failed", "The request is invalid.", errors)


def idempotency_key_reused() -> ApiProblem:
    return ApiProblem(
        422, "idempotency-key-reused", "Idempotency key reused",
        "This Idempotency-Key was already used with a different request body.",
    )  # fmt: skip


def _render(request: Request, problem: ApiProblem) -> JSONResponse:
    body = problem.problem.model_copy(update={"instance": request.url.path})
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True),
        status_code=problem.status,
        headers=problem.headers,
        media_type=PROBLEM_JSON,
    )


def _field_error(error: dict[str, Any]) -> FieldError:
    """Pydantic error -> RFC 9457 `errors` entry pointing at the offending field."""
    where, *path = error["loc"]
    if where == "body":
        return FieldError(pointer="".join(f"/{p}" for p in path), detail=error["msg"])
    return FieldError(parameter=str(path[0]) if path else where, detail=error["msg"])


def install_problem_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiProblem)
    async def api_problem(request: Request, exc: ApiProblem) -> JSONResponse:
        return _render(request, exc)

    @app.exception_handler(RequestValidationError)
    async def request_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = list(exc.errors())
        # Malformed JSON, or a missing/invalid required header, means the request could not
        # be processed at all: 400. Readable but invalid content: 422.
        if any(e["type"] == "json_invalid" for e in errors):
            return _render(request, ApiProblem(400, "bad-request", "Bad request", "The body is not valid JSON."))
        header_errors = [e for e in errors if e["loc"][0] == "header"]
        if header_errors:
            return _render(
                request,
                ApiProblem(
                    400, "bad-request", "Bad request", "A required header is missing or invalid.",
                    [_field_error(e) for e in header_errors],
                ),
            )  # fmt: skip
        return _render(request, validation([_field_error(e) for e in errors]))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Raised by the router itself, e.g. an unknown path.
        if exc.status_code == 404:
            return _render(request, not_found(f"No route for {request.method} {request.url.path}."))
        if exc.status_code == 405:
            # RFC 9110: a 405 must list the allowed methods. Starlette's own Allow header only
            # names the first matching route's methods, so collect them from every route.
            allowed = sorted(
                method
                for route in request.app.routes
                if isinstance(route, Route) and route.matches(request.scope)[0] != Match.NONE
                for method in route.methods or ()
            )
            headers = {"Allow": ", ".join(allowed)}
            return _render(request, ApiProblem(405, "method-not-allowed", "Method not allowed", headers=headers))
        return _render(request, ApiProblem(exc.status_code, "bad-request", "Bad request", str(exc.detail)))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        # Uvicorn still logs the real error; the client never sees internals.
        return _render(
            request,
            ApiProblem(500, "internal-error", "Internal server error", "An unexpected error occurred."),
        )
