"""Server-side paging is a project rule, so it gets a test rather than a comment.

Two things are asserted: a page really is a page (the payload never contains the
whole table), and `sort` cannot name a column that is not on the whitelist —
which is what stops the parameter becoming an injection point.
"""

from src.catalog.embedding_models import KbDocument
from src.core.pagination import MAX_PAGE_SIZE, apply_sort
from tests.conftest import login


async def seed_documents(session, count: int) -> None:
    session.add_all(
        [
            KbDocument(workspace_id=1, title=f"Tài liệu {index:03d}", raw_text="nội dung")
            for index in range(count)
        ]
    )
    await session.commit()


async def test_a_page_ships_one_page(client, seeded, session):
    await seed_documents(session, 55)
    await login(client)

    body = (await client.get("/api/admin/kb/documents?page=2&size=20")).json()
    assert body["total"] == 55
    assert body["page"] == 2
    assert len(body["items"]) == 20


async def test_size_is_capped(client, seeded, session):
    """A client asking for the whole table gets a 422, not the whole table."""
    await seed_documents(session, 5)
    await login(client)

    response = await client.get(f"/api/admin/kb/documents?size={MAX_PAGE_SIZE + 1}")
    assert response.status_code == 422


async def test_search_filters_in_sql(client, seeded, session):
    await seed_documents(session, 30)
    await login(client)

    body = (await client.get("/api/admin/kb/documents?q=Tài liệu 007")).json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "Tài liệu 007"


async def test_sort_accepts_a_whitelisted_column(client, seeded, session):
    await seed_documents(session, 3)
    await login(client)

    body = (await client.get("/api/admin/kb/documents?sort=title")).json()
    titles = [item["title"] for item in body["items"]]
    assert titles == sorted(titles)


async def test_unknown_sort_column_falls_back_instead_of_reaching_sql(client, seeded, session):
    """The whitelist in `apply_sort` is the injection control."""
    await seed_documents(session, 3)
    await login(client)

    response = await client.get("/api/admin/kb/documents?sort=title;DROP TABLE kb_document")
    assert response.status_code == 200
    assert response.json()["total"] == 3

    # And the table is still there.
    assert (await client.get("/api/admin/kb/documents")).json()["total"] == 3


def test_apply_sort_ignores_columns_outside_the_whitelist():
    from sqlalchemy import select

    stmt = apply_sort(
        select(KbDocument), KbDocument, "raw_text", allowed={"id", "title"}, default="-id"
    )
    compiled = str(stmt)
    assert "ORDER BY kb_document.id DESC" in compiled
    assert "raw_text" not in compiled.split("ORDER BY")[1]
