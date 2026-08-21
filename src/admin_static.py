"""Serve the built admin SPA and the widget bundle from the API process.

In production Caddy serves these directly and never reaches Python (see
`docker/Caddyfile`). This module is what makes a plain `uvicorn src.app.main:app`
work with no reverse proxy — a single-container deploy, a demo, or a developer
who does not want to run Vite.

If the build directories are absent nothing is mounted and the API behaves
exactly as before: an unbuilt frontend must not stop the backend from booting.

The SPA is client-routed, so any unknown path under the mount returns
`index.html` and lets the router decide. That fallback is scoped to the SPA mount
alone — it must never swallow a mistyped `/api/...` path and turn a 404 into a
page of HTML.
"""

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ADMIN_DIST = PROJECT_ROOT / "admin" / "dist"
WIDGET_DIST = PROJECT_ROOT / "widget" / "dist"

ADMIN_MOUNT = "/admin"
WIDGET_MOUNT = "/widget"


def _looks_like_an_asset(path: str) -> bool:
    """Does this path name a FILE rather than a client route?

    `/config` is a route; `/assets/index-a1b2c3.js` is a file. The distinction
    matters after a redeploy: a browser holding a cached `index.html` asks for
    asset names that no longer exist, and answering those with `index.html`
    hands back HTML where a script was expected. The console then reports a
    strict-MIME error, which says nothing about the real problem. A plain 404
    lets the browser fail honestly and reload.
    """
    return "." in path.rsplit("/", 1)[-1]


class SpaFiles(StaticFiles):
    """StaticFiles that answers a missing ROUTE with `index.html`.

    With `html=True`, Starlette RAISES a 404 rather than returning one, so
    catching the exception is what actually intercepts a client route — checking
    `response.status_code` never fires.
    """

    async def get_response(self, path: str, scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or _looks_like_an_asset(path):
                raise
            return FileResponse(Path(str(self.directory)) / "index.html")


def mount_frontends(app: FastAPI) -> None:
    """Mount whichever frontend builds exist. Absent builds are not an error."""
    if WIDGET_DIST.is_dir():
        # Plain StaticFiles: the widget is one JS file plus a demo page, and a
        # missing file there should stay a 404.
        app.mount(WIDGET_MOUNT, StaticFiles(directory=WIDGET_DIST), name="widget")
        logger.info("widget_static_mounted", extra={"path": str(WIDGET_DIST)})

    if (ADMIN_DIST / "index.html").is_file():
        app.mount(ADMIN_MOUNT, SpaFiles(directory=ADMIN_DIST, html=True), name="admin")
        logger.info("admin_static_mounted", extra={"path": str(ADMIN_DIST)})
