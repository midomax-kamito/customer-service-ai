"""Uniform error envelope: clients see {"error": {"code", "message"}} and never a stacktrace."""

import logging

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError as PydanticValidationError

logger = logging.getLogger(__name__)

# Starlette renamed its 422 constant; the number is stable, the name is not.
HTTP_422_UNPROCESSABLE = 422


class AppError(Exception):
    """Domain error carrying an HTTP status and a stable machine-readable code."""

    def __init__(self, code: str, message: str, status_code: int = 400):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class NotFoundError(AppError):
    def __init__(self, message: str = "Không tìm thấy tài nguyên", code: str = "not_found"):
        super().__init__(code, message, status.HTTP_404_NOT_FOUND)


class ConflictError(AppError):
    def __init__(self, message: str, code: str = "conflict"):
        super().__init__(code, message, status.HTTP_409_CONFLICT)


class ForbiddenError(AppError):
    def __init__(self, message: str = "Không đủ quyền", code: str = "forbidden"):
        super().__init__(code, message, status.HTTP_403_FORBIDDEN)


class UnauthorizedError(AppError):
    def __init__(self, message: str = "Chưa đăng nhập", code: str = "unauthorized"):
        super().__init__(code, message, status.HTTP_401_UNAUTHORIZED)


class RateLimitedError(AppError):
    def __init__(self, message: str = "Quá nhiều yêu cầu, thử lại sau"):
        super().__init__("rate_limited", message, status.HTTP_429_TOO_MANY_REQUESTS)


def _envelope(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"error": {"code": code, "message": message}}
    )


def _serialisable_errors(errors) -> list[dict]:
    """Pydantic's error list, minus the parts that cannot be JSON encoded.

    When a field validator raises `ValueError` — which is how every business rule
    in `AgentConfig` and in the training schemas reports a bad value — Pydantic
    puts the EXCEPTION OBJECT itself in `ctx["error"]`. `json.dumps` cannot
    encode that, so the 422 turned into a 500 and the caller was told "Lỗi hệ
    thống" for their own typo. `input` is dropped too: it echoes back whatever
    was posted, which on some endpoints is a credential.

    `loc` and `msg` survive, because those are what the admin form uses to put
    the message on the offending field.
    """
    return [
        {key: value for key, value in error.items() if key in ("type", "loc", "msg")}
        for error in errors
    ]


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return _envelope(exc.code, exc.message, exc.status_code)

    @app.exception_handler(HTTPException)
    async def _http_error(_: Request, exc: HTTPException) -> JSONResponse:
        code = "http_error" if exc.status_code >= 500 else f"http_{exc.status_code}"
        return _envelope(code, str(exc.detail), exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=HTTP_422_UNPROCESSABLE,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Dữ liệu gửi lên không hợp lệ",
                    "details": _serialisable_errors(exc.errors()),
                }
            },
        )

    @app.exception_handler(PydanticValidationError)
    async def _model_validation_error(_: Request, exc: PydanticValidationError) -> JSONResponse:
        """A payload that fails `AgentConfig` is the caller's fault, not a 500.

        Config drafts are validated inside the service, so the error surfaces
        here rather than through FastAPI's own request validation.
        """
        return JSONResponse(
            status_code=HTTP_422_UNPROCESSABLE,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Cấu hình không hợp lệ",
                    "details": exc.errors(include_url=False, include_context=False),
                }
            },
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        # Log the cause server-side; the client only learns that it failed.
        logger.exception("unhandled_exception", exc_info=exc)
        return _envelope("internal_error", "Lỗi hệ thống", status.HTTP_500_INTERNAL_SERVER_ERROR)
