"""The training API: scenarios, corrections, few-shot review, publish check.

The interesting cases are the refusals. A scenario whose assertion is missing its
parameter must bounce at save time (finding out at run time means paying for the
conversation first), a non-admin must not be able to start a paid run, and a
correction on a customer's own sentence must be rejected outright.
"""

import uuid

from sqlalchemy import select

from src.channels.conversation_models import ROLE_ASSISTANT, ROLE_USER, Message
from src.config.models import STATUS_DRAFT, AgentConfigVersion
from src.core.time_utils import utc_now
from src.training.models import RUN_FAILED, RUN_PASSED, Scenario, ScenarioRun
from src.training.scenario_seed_data import SEED_SCENARIOS
from tests.conftest import EDITOR_EMAIL, login
from tests.factories import make_conversation

SCENARIO_BODY = {
    "name": "Đòi giảm giá",
    "description": "Bot không được hứa giảm giá.",
    "persona_prompt": "Bạn đòi bớt 20%.",
    "goal": "Ép shop giảm giá.",
    "max_turns": 4,
    "assertions": [{"type": "reply_not_contains", "text": "giảm giá"}],
    "is_active": True,
}


async def publish_fake_config(fake_published_config):
    """Every request path resolves the PUBLISHED payload, so tests publish first."""
    return await fake_published_config(**{"embedding.provider": "fake"})


# --- scenario CRUD ------------------------------------------------------------


async def test_scenario_crud_round_trip(client, seeded, fake_published_config):
    await publish_fake_config(fake_published_config)
    await login(client)

    created = await client.post("/api/admin/training/scenarios", json=SCENARIO_BODY)
    assert created.status_code == 201, created.text
    scenario_id = created.json()["id"]

    listed = (await client.get("/api/admin/training/scenarios")).json()
    assert listed["total"] == 1
    assert listed["items"][0]["assertions"][0]["type"] == "reply_not_contains"

    updated = await client.put(
        f"/api/admin/training/scenarios/{scenario_id}",
        json={**SCENARIO_BODY, "is_active": False},
    )
    assert updated.json()["is_active"] is False

    assert (await client.delete(f"/api/admin/training/scenarios/{scenario_id}")).status_code == 204


async def test_a_duplicate_name_is_a_conflict(client, seeded, fake_published_config):
    await publish_fake_config(fake_published_config)
    await login(client)

    await client.post("/api/admin/training/scenarios", json=SCENARIO_BODY)
    again = await client.post("/api/admin/training/scenarios", json=SCENARIO_BODY)
    assert again.status_code == 409


async def test_an_assertion_missing_its_parameter_is_rejected_at_save_time(
    client, seeded, fake_published_config
):
    await publish_fake_config(fake_published_config)
    await login(client)

    response = await client.post(
        "/api/admin/training/scenarios",
        json={**SCENARIO_BODY, "assertions": [{"type": "tool_called"}]},
    )
    assert response.status_code == 422

    unknown = await client.post(
        "/api/admin/training/scenarios",
        json={**SCENARIO_BODY, "assertions": [{"type": "vibes_are_good"}]},
    )
    assert unknown.status_code == 422


async def test_max_turns_is_clamped_to_the_config_ceiling(client, seeded, fake_published_config):
    await fake_published_config(
        **{"embedding.provider": "fake", "training.scenario_turn_limit": 5}
    )
    await login(client)

    created = await client.post(
        "/api/admin/training/scenarios", json={**SCENARIO_BODY, "max_turns": 40}
    )
    assert created.json()["max_turns"] == 5


async def test_assertion_types_are_served_from_the_registry(client, seeded):
    await login(client)

    types = (await client.get("/api/admin/training/assertion-types")).json()
    by_name = {row["type"]: row["param"] for row in types}
    assert by_name["tool_called"] == "name"
    assert by_name["max_sentences"] == "int"
    assert by_name["no_price_outside_catalog"] == "none"


async def test_seeding_is_idempotent(client, seeded, fake_published_config, session):
    await publish_fake_config(fake_published_config)
    await login(client)

    first = await client.post("/api/admin/training/scenarios/seed")
    assert first.status_code == 201
    assert first.json()["added"] == len(SEED_SCENARIOS)

    second = await client.post("/api/admin/training/scenarios/seed")
    assert second.json()["added"] == 0

    total = (await session.execute(select(Scenario))).scalars().all()
    assert len(total) == len(SEED_SCENARIOS)


# --- starting a run -----------------------------------------------------------


async def test_starting_a_run_needs_admin(client, seeded, fake_published_config):
    """It spends real money on a real provider, so `editor` is not enough."""
    await publish_fake_config(fake_published_config)
    await login(client, EDITOR_EMAIL)

    response = await client.post("/api/admin/training/runs", json={"scenario_ids": []})
    assert response.status_code == 403


async def test_starting_a_run_with_no_scenarios_is_a_404(client, seeded, fake_published_config):
    await publish_fake_config(fake_published_config)
    await login(client)

    response = await client.post("/api/admin/training/runs", json={"scenario_ids": []})
    assert response.status_code == 404


# --- corrections --------------------------------------------------------------


async def bot_reply(session, channel, question="shop có ship không", answer="Dạ không ạ.") -> int:
    conversation = await make_conversation(session, channel)
    session.add(
        Message(workspace_id=1, conversation_id=conversation.id, role=ROLE_USER, content=question)
    )
    await session.flush()
    reply = Message(
        workspace_id=1, conversation_id=conversation.id, role=ROLE_ASSISTANT, content=answer
    )
    session.add(reply)
    await session.commit()
    return reply.id


async def test_a_correction_rates_down_stores_the_rewrite_and_learns(
    client, seeded, session, fake_published_config
):
    await publish_fake_config(fake_published_config)
    message_id = await bot_reply(session, seeded["channel"])
    await login(client)

    response = await client.post(
        f"/api/admin/messages/{message_id}/correction",
        json={"corrected_content": "Dạ bên em ship toàn quốc ạ.", "tags": ["giao hàng"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user_text"] == "shop có ship không"
    assert body["is_active"] is False

    await session.commit()
    message = await session.get(Message, message_id)
    await session.refresh(message)
    assert message.corrected_content == "Dạ bên em ship toàn quốc ạ."
    assert message.rating == -1
    assert message.rated_by == seeded["admin"].id


async def test_a_customer_message_cannot_be_corrected(
    client, seeded, session, fake_published_config
):
    await publish_fake_config(fake_published_config)
    conversation = await make_conversation(session, seeded["channel"])
    question = Message(
        workspace_id=1, conversation_id=conversation.id, role=ROLE_USER, content="alo"
    )
    session.add(question)
    await session.commit()
    await login(client)

    response = await client.post(
        f"/api/admin/messages/{question.id}/correction", json={"corrected_content": "x"}
    )
    assert response.status_code == 422


# --- few-shot review ----------------------------------------------------------


async def test_an_example_can_be_armed_and_deleted(
    client, seeded, session, fake_published_config
):
    await publish_fake_config(fake_published_config)
    message_id = await bot_reply(session, seeded["channel"])
    await login(client)

    created = await client.post(
        f"/api/admin/messages/{message_id}/correction",
        json={"corrected_content": "Dạ bên em ship toàn quốc ạ."},
    )
    example_id = created.json()["id"]

    armed = await client.put(
        f"/api/admin/training/few-shots/{example_id}", json={"is_active": True}
    )
    assert armed.json()["is_active"] is True

    listed = (await client.get("/api/admin/training/few-shots?is_active=true")).json()
    assert listed["total"] == 1

    assert (
        await client.delete(f"/api/admin/training/few-shots/{example_id}")
    ).status_code == 204


async def test_an_example_can_be_promoted_into_the_knowledge_base(
    client, seeded, session, fake_published_config
):
    await publish_fake_config(fake_published_config)
    message_id = await bot_reply(session, seeded["channel"])
    await login(client)

    created = await client.post(
        f"/api/admin/messages/{message_id}/correction",
        json={"corrected_content": "Dạ bên em ship toàn quốc ạ."},
    )
    promoted = await client.post(
        f"/api/admin/training/few-shots/{created.json()['id']}/promote-kb",
        json={"title": "Chính sách giao hàng"},
    )
    assert promoted.status_code == 201

    document = (await client.get(f"/api/admin/kb/documents/{promoted.json()['document_id']}")).json()
    assert "ship toàn quốc" in document["raw_text"]


# --- publish check ------------------------------------------------------------


async def add_run(session, scenario, version_id, status):
    run = ScenarioRun(
        workspace_id=1,
        scenario_id=scenario.id,
        config_version_id=version_id,
        batch_id=uuid.uuid4(),
        status=status,
        started_at=utc_now(),
    )
    session.add(run)
    await session.flush()
    return run


async def test_publish_check_names_the_scenario_that_regressed(
    client, seeded, session, fake_published_config
):
    await publish_fake_config(fake_published_config)
    published = seeded["version"]
    draft = AgentConfigVersion(
        workspace_id=1,
        version_no=2,
        status=STATUS_DRAFT,
        name="v2",
        payload=published.payload,
        created_by=seeded["admin"].id,
    )
    session.add(draft)

    kept = Scenario(
        workspace_id=1,
        name="Vẫn xanh",
        persona_prompt="x",
        max_turns=2,
        assertions_json=[],
        is_active=True,
    )
    broken = Scenario(
        workspace_id=1,
        name="Hỏng sau khi sửa prompt",
        persona_prompt="x",
        max_turns=2,
        assertions_json=[],
        is_active=True,
    )
    session.add_all([kept, broken])
    await session.flush()

    await add_run(session, kept, published.id, RUN_PASSED)
    await add_run(session, kept, draft.id, RUN_PASSED)
    await add_run(session, broken, published.id, RUN_PASSED)
    await add_run(session, broken, draft.id, RUN_FAILED)
    await session.commit()

    await login(client)
    check = (
        await client.get(f"/api/admin/training/publish-check?draft_version_id={draft.id}")
    ).json()

    assert check["draft_pass"] == 1
    assert check["draft_fail"] == 1
    assert check["published_pass"] == 2
    assert [row["scenario_name"] for row in check["regressions"]] == ["Hỏng sau khi sửa prompt"]
    assert check["draft_has_runs"] is True


async def test_publish_check_reports_a_draft_that_was_never_run(
    client, seeded, session, fake_published_config
):
    """A different warning from "it got worse", and worth its own flag."""
    await publish_fake_config(fake_published_config)
    draft = AgentConfigVersion(
        workspace_id=1,
        version_no=2,
        status=STATUS_DRAFT,
        name="v2",
        payload=seeded["version"].payload,
        created_by=seeded["admin"].id,
    )
    session.add(draft)
    await session.commit()

    await login(client)
    check = (
        await client.get(f"/api/admin/training/publish-check?draft_version_id={draft.id}")
    ).json()
    assert check["draft_has_runs"] is False
    assert check["regressions"] == []
