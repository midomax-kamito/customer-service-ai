"""The built frontends are served, and the SPA fallback does not eat the API.

`SpaFiles` answers unknown paths with `index.html`. The failure mode worth a
test is that fallback reaching too far: a mistyped `/api/...` must stay a JSON
404, not become a page of HTML that a fetch then fails to parse.

Skipped when the frontends have not been built — a backend-only checkout must
still have a green suite.
"""

import pytest

from src.admin_static import ADMIN_DIST, WIDGET_DIST

admin_built = pytest.mark.skipif(
    not (ADMIN_DIST / "index.html").is_file(), reason="admin chưa build"
)
widget_built = pytest.mark.skipif(
    not (WIDGET_DIST / "widget.js").is_file(), reason="widget chưa build"
)


@widget_built
async def test_widget_bundle_is_served(client):
    response = await client.get("/widget/widget.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]


@widget_built
async def test_demo_page_ships_with_the_bundle(client):
    response = await client.get("/widget/demo.html")
    assert response.status_code == 200
    assert "widget.js" in response.text


@widget_built
async def test_a_missing_widget_file_stays_a_404(client):
    """The widget mount has no SPA fallback — a typo there is a typo."""
    assert (await client.get("/widget/khong-co-file.js")).status_code == 404


@admin_built
async def test_deep_links_fall_back_to_the_spa(client):
    """A refresh on /admin/config must load the app, not a 404."""
    response = await client.get("/admin/config")
    assert response.status_code == 200
    assert "<div id=\"root\">" in response.text


@admin_built
async def test_a_missing_asset_stays_a_404(client):
    """A stale browser must fail honestly, not receive HTML where a script goes.

    After a redeploy the asset filenames change, and a browser holding the old
    `index.html` asks for names that no longer exist. Serving `index.html` there
    produces a strict-MIME console error that hides the real cause; a 404 makes
    the browser reload instead.
    """
    response = await client.get("/admin/assets/index-DEADBEEF.js")
    assert response.status_code == 404


@admin_built
async def test_the_spa_fallback_does_not_swallow_api_404s(client, seeded):
    response = await client.get("/api/admin/khong-ton-tai")
    assert response.status_code == 404
    assert "text/html" not in response.headers.get("content-type", "")
