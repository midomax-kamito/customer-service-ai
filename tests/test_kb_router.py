"""Knowledge base API: CRUD, the upload gate, and the cost estimate.

The upload gate is the interesting part. A browser labels files from their
extension and an operator can rename anything, so the test feeds it a real PNG
header with a text extension and a UTF-8 lie, and expects both to bounce.
"""

from tests.conftest import EDITOR_EMAIL, login

PNG_HEADER = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


async def create_document(client, title="Chính sách đổi trả", text="Đổi trả trong 7 ngày."):
    return await client.post(
        "/api/admin/kb/documents", json={"title": title, "raw_text": text}
    )


async def test_crud_round_trip(client, seeded):
    await login(client)

    created = await create_document(client)
    assert created.status_code == 201, created.text
    document_id = created.json()["id"]

    listed = (await client.get("/api/admin/kb/documents")).json()
    assert listed["total"] == 1
    assert listed["items"][0]["chunk_count"] == 0  # saved but not embedded yet
    assert "raw_text" not in listed["items"][0]  # list pages never ship the prose

    updated = await client.put(
        f"/api/admin/kb/documents/{document_id}",
        json={"title": "Chính sách đổi trả v2", "raw_text": "Đổi trả trong 14 ngày.", "is_active": True},
    )
    assert updated.json()["raw_text"].endswith("14 ngày.")

    assert (await client.delete(f"/api/admin/kb/documents/{document_id}")).status_code == 204
    assert (await client.get("/api/admin/kb/documents")).json()["total"] == 0


async def test_upload_rejects_a_binary_file(client, seeded):
    await login(client)
    response = await client.post(
        "/api/admin/kb/documents/upload",
        files={"file": ("anh.png", PNG_HEADER, "image/png")},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "kb_upload_rejected"


async def test_upload_rejects_binary_content_wearing_a_txt_name(client, seeded):
    """The extension check is not the real gate — the decode is."""
    await login(client)
    response = await client.post(
        "/api/admin/kb/documents/upload",
        files={"file": ("tai-lieu.txt", PNG_HEADER, "text/plain")},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "kb_upload_not_text"


async def test_upload_accepts_markdown(client, seeded):
    await login(client)
    response = await client.post(
        "/api/admin/kb/documents/upload",
        files={"file": ("faq.md", "# FAQ\n\nGiao hàng 2-3 ngày.".encode(), "text/markdown")},
    )
    assert response.status_code == 201, response.text
    assert response.json()["source_type"] == "file"
    assert response.json()["file_name"] == "faq.md"


async def test_reindex_estimate_reports_tokens_and_vnd(client, seeded):
    """The confirmation dialog needs a number before anyone spends money."""
    await login(client)
    await create_document(client, text="Chính sách bảo hành. " * 500)

    estimate = (await client.get("/api/admin/kb/reindex-estimate")).json()
    assert estimate["documents"] == 1
    assert estimate["chunks"] >= 1
    assert estimate["tokens"] > 0
    assert float(estimate["cost_vnd"]) >= 0
    assert estimate["model"]


async def test_estimate_of_an_empty_knowledge_base_is_zero(client, seeded):
    await login(client)
    estimate = (await client.get("/api/admin/kb/reindex-estimate")).json()
    assert (estimate["documents"], estimate["chunks"], estimate["tokens"]) == (0, 0, 0)
    # Decimal serialises as a JSON string so no precision is lost in transit;
    # the SPA parses it and only ever formats it.
    assert float(estimate["cost_vnd"]) == 0.0


async def test_reindex_requires_admin(client, seeded):
    """Spending embedding tokens is an admin action, like a sync."""
    await login(client, EDITOR_EMAIL)
    assert (await client.post("/api/admin/kb/reindex")).status_code == 403


async def test_kb_requires_authentication(client, seeded):
    assert (await client.get("/api/admin/kb/documents")).status_code == 401
