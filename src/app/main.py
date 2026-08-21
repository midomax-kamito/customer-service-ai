"""FastAPI application factory."""

from fastapi import FastAPI

from src.admin_static import mount_frontends
from src.app.lifespan import lifespan
from src.app.middleware import RequestContextMiddleware
from src.app.rate_limit_middleware import RateLimitMiddleware
from src.app.router import api_router
from src.app.settings import get_settings
from src.channels.web.cors import WidgetCorsMiddleware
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
    # Outside the rate limiter so a rejected origin never spends a token bucket
    # slot, and so a preflight is answered without touching the database twice.
    app.add_middleware(WidgetCorsMiddleware)
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(api_router)
    # Mounted last: routes win over static, so a built SPA can never shadow an
    # API path. Deliberately NO GZipMiddleware anywhere in this stack — gzip
    # buffers, and buffering an SSE stream is the same as breaking it
    # (researcher-01 §5). Compression is Caddy's job, with the stream routes
    # excluded there.
    mount_frontends(app)
    return app


app = create_app()
