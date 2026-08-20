"""Config engine: draft, publish, rollback, cache invalidation and the C4 gate."""

from sqlalchemy import select

from src.config.models import STATUS_ARCHIVED, STATUS_PUBLISHED, AgentConfigVersion, ConfigAuditLog
from src.config.resolver import cache_key, get_active_config
from tests.conftest import ADMIN_EMAIL, EDITOR_EMAIL, login


async def _draft_from_active(client, patch: dict) -> tuple[int, dict]:
    """Create a draft off the published version and apply `patch` to its payload."""
    created = await client.post("/api/admin/config/versions", json={"name": "draft"})
    assert created.status_code == 201, created.text
    draft = created.json()

    payload = draft["payload"]
    for dotted, value in patch.items():
        section, _, field = dotted.partition(".")
        payload[section][field] = value

    updated = await client.put(
        f"/api/admin/config/versions/{draft['id']}", json={"payload": payload}
    )
    assert updated.status_code == 200, updated.text
    return draft["id"], payload


async def test_publish_makes_the_new_prompt_active(client, seeded, session):
    await login(client, EDITOR_EMAIL)
    draft_id, _ = await _draft_from_active(client, {"persona.system_prompt": "Prompt mới"})

    published = await client.post(f"/api/admin/config/versions/{draft_id}/publish")
    assert published.status_code == 200, published.text

    # Read through the resolver, i.e. the same path the agent uses at runtime.
    config = await get_active_config(session, 1)
    assert config.persona.system_prompt == "Prompt mới"


async def test_publish_invalidates_the_cache(client, seeded, session, fake_redis):
    await login(client)
    await get_active_config(session, 1)
    assert await fake_redis.get(cache_key(1)) is not None

    draft_id, _ = await _draft_from_active(client, {"persona.system_prompt": "Khác"})
    await client.post(f"/api/admin/config/versions/{draft_id}/publish")

    assert await fake_redis.get(cache_key(1)) is None


async def test_only_one_version_is_published(client, seeded, session):
    await login(client)
    draft_id, _ = await _draft_from_active(client, {"persona.max_sentences": 3})
    await client.post(f"/api/admin/config/versions/{draft_id}/publish")

    rows = (
        (
            await session.execute(
                select(AgentConfigVersion).where(AgentConfigVersion.status == STATUS_PUBLISHED)
            )
        )
        .scalars()
        .all()
    )

    assert len(rows) == 1
    assert rows[0].id == draft_id

    # The API wrote through its own session; refresh to see the committed state.
    previous = await session.get(AgentConfigVersion, seeded["version"].id)
    await session.refresh(previous)
    assert previous.status == STATUS_ARCHIVED


async def test_invalid_payload_is_rejected_before_storage(client, seeded):
    await login(client)
    created = await client.post("/api/admin/config/versions", json={"name": "bad"})
    payload = created.json()["payload"]
    payload["rag"]["top_k"] = 999  # schema allows 1..20

    response = await client.put(
        f"/api/admin/config/versions/{created.json()['id']}", json={"payload": payload}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_payment_timeout_must_exceed_reservation_ttl(client, seeded):
    await login(client)
    created = await client.post("/api/admin/config/versions", json={"name": "bad-ttl"})
    payload = created.json()["payload"]
    payload["orders"]["payment_timeout_minutes"] = 10
    payload["orders"]["reservation_ttl_minutes"] = 15

    response = await client.put(
        f"/api/admin/config/versions/{created.json()['id']}", json={"payload": payload}
    )

    assert response.status_code == 422


async def test_model_without_a_price_is_rejected(client, seeded):
    await login(client)
    created = await client.post("/api/admin/config/versions", json={"name": "unpriced"})
    payload = created.json()["payload"]
    payload["llm"]["model"] = "some-model-nobody-priced"

    response = await client.put(
        f"/api/admin/config/versions/{created.json()['id']}", json={"payload": payload}
    )

    assert response.status_code == 422


async def test_editor_cannot_publish_a_protected_path(client, seeded):
    """C4: an editor may draft `payment.account_number` but not make it live."""
    await login(client, EDITOR_EMAIL)
    draft_id, _ = await _draft_from_active(client, {"payment.account_number": "0123456789"})

    response = await client.post(f"/api/admin/config/versions/{draft_id}/publish")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "protected_config_path"
    assert "payment.account_number" in response.json()["error"]["message"]


async def test_admin_can_publish_a_protected_path(client, seeded):
    await login(client, ADMIN_EMAIL)
    draft_id, _ = await _draft_from_active(client, {"payment.account_number": "0123456789"})

    response = await client.post(f"/api/admin/config/versions/{draft_id}/publish")

    assert response.status_code == 200, response.text


async def test_rollback_creates_a_new_version_and_keeps_history(client, seeded, session):
    await login(client)
    original_payload = seeded["version"].payload["persona"]["system_prompt"]

    draft_id, _ = await _draft_from_active(client, {"persona.system_prompt": "Bản lỗi"})
    await client.post(f"/api/admin/config/versions/{draft_id}/publish")

    response = await client.post(f"/api/admin/config/versions/{seeded['version'].id}/rollback")
    assert response.status_code == 200, response.text
    rolled_back = response.json()

    # A brand new version number, not an edit of the old row.
    assert rolled_back["version_no"] > 2
    assert rolled_back["parent_version_id"] == seeded["version"].id
    assert rolled_back["payload"]["persona"]["system_prompt"] == original_payload

    broken = await session.get(AgentConfigVersion, draft_id)
    assert broken.payload["persona"]["system_prompt"] == "Bản lỗi"


async def test_audit_log_records_every_write(client, seeded, session):
    await login(client)
    draft_id, _ = await _draft_from_active(client, {"persona.max_sentences": 2})
    await client.post(f"/api/admin/config/versions/{draft_id}/publish")

    actions = (
        (await session.execute(select(ConfigAuditLog.action).order_by(ConfigAuditLog.id)))
        .scalars()
        .all()
    )

    assert actions == ["create_draft", "update_draft", "publish"]


async def test_version_list_is_paginated_server_side(client, seeded):
    await login(client)
    for _ in range(3):
        await client.post("/api/admin/config/versions", json={"name": "d"})

    response = await client.get("/api/admin/config/versions?page=1&size=2")
    body = response.json()

    assert response.status_code == 200
    assert body["total"] == 4
    assert len(body["items"]) == 2
    assert "payload" not in body["items"][0]


async def test_diff_flags_protected_paths(client, seeded):
    await login(client)
    draft_id, _ = await _draft_from_active(client, {"llm.provider": "openai"})

    response = await client.get(
        f"/api/admin/config/diff?from_version_id={seeded['version'].id}&to_version_id={draft_id}"
    )
    body = response.json()

    assert response.status_code == 200
    assert body["protected_paths"] == ["llm.provider"]
    assert any(c["path"] == "llm.provider" and c["new"] == "openai" for c in body["changes"])
