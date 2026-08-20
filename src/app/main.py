"""FastAPI application factory."""

from fastapi import FastAPI

from src.app.lifespan import lifespan
from src.app.middleware import RequestContextMiddleware
from src.app.rate_limit_middleware import RateLimitMiddleware
from src.app.router import api_router
from src.app.settings import get_settings
from src.core.errors import register_error_handlers
from src.core.logging import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Customer Service AI",
        version="0.1.0",
        lifespan=lifespan,
        # Interactive docs are useful in development and are attack surface in
        # production, where the admin SPA is the only intended client.
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    # Starlette makes the last-added middleware the outermost one. Request
    # context therefore wraps rate limiting, so a 429 still carries a request id
    # and still gets logged like any other response.
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
