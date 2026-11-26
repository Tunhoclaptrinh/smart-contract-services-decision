"""Errors as RFC 9457 problem details, the same body the Node chassis returns.

Raise `Problem(status, "CODE")` for a business rule; validation errors of request bodies become 400
with one entry per field in `errors`.
"""

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

TITLES = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    409: "Conflict",
    413: "Payload Too Large",
    422: "Unprocessable Content",
    429: "Too Many Requests",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}


class Problem(Exception):
    """A business or authorization failure with a stable UPPER_SNAKE_CASE code."""

    def __init__(self, status: int, code: str, errors: list[dict] | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.errors = errors or []


def problem_body(status: int, code: str, request: Request, errors: list[dict] | None = None):
    request_id = getattr(request.state, "request_id", None)
    body = {
        "type": "urn:problem:" + code.split(":")[0].lower().replace("_", "-"),
        "title": TITLES.get(status, "Error"),
        "status": status,
        "detail": code,
        "instance": request.url.path,
        "code": code,
        "traceId": request_id,
        # Kept for clients written against { statusCode, code, message, requestId }.
        "statusCode": status,
        "message": code,
        "requestId": request_id,
    }
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


_CODES = {
    "missing": "REQUIRED",
    "string_type": "INVALID_STRING",
    "string_too_long": "INVALID_STRING",
    "string_too_short": "INVALID_STRING",
    "int_parsing": "INVALID_NUMBER",
    "int_type": "INVALID_NUMBER",
    "float_parsing": "INVALID_NUMBER",
    "decimal_parsing": "INVALID_NUMBER",
    "bool_parsing": "INVALID_BOOLEAN",
    "literal_error": "INVALID_OPTION",
    "enum": "INVALID_OPTION",
    "extra_forbidden": "UNKNOWN_FIELD",
    "list_type": "INVALID_ARRAY",
    "json_invalid": "INVALID_JSON",
}


def field_issues(exc: RequestValidationError) -> list[dict]:
    issues = []
    for err in exc.errors():
        loc = [str(p) for p in err.get("loc", []) if p not in ("body", "query", "path")]
        issues.append(
            {"field": ".".join(loc), "code": _CODES.get(err.get("type", ""), "INVALID_VALUE")}
        )
    return issues


def install(app):
    @app.exception_handler(Problem)
    async def _problem(request: Request, exc: Problem):
        return problem_body(exc.status, exc.code, request, exc.errors)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        issues = field_issues(exc)
        first = issues[0] if issues else {"field": "", "code": "VALIDATION_FAILED"}
        code = f"{first['code']}:{first['field']}" if first["field"] else first["code"]
        return problem_body(400, code, request, issues)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code = (
            exc.detail
            if isinstance(exc.detail, str) and exc.detail.isupper()
            else ("NOT_FOUND" if exc.status_code == 404 else f"HTTP_{exc.status_code}")
        )
        return problem_body(exc.status_code, code, request)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        return problem_body(500, "INTERNAL_ERROR", request)
