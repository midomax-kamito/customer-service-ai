"""Learning from a correction, and getting the right examples back out.

The retrieval here runs against real pgvector with the deterministic fake
embedder (`FakeEmbeddingProvider`): same text in, same vector out, similar texts
sharing leading bytes. That is enough to prove the SELECTION rules — top-k,
inactive excluded, model mismatch excluded — which is what this file is about.
Retrieval *quality* is a different question and is not measured with a fake.
"""

import pytest

from src.agent import context_builder
from src.agent.llm.embedding_provider import FakeEmbeddingProvider
from src.channels.conversation_models import ROLE_ASSISTANT, ROLE_USER, Message
from src.config.defaults import DEFAULT_EMBEDDING_DIM
from src.training.few_shot_service import (
    create_from_correction,
    fit_examples,
    format_few_shot_block,
    select_relevant,
)
from src.training.models import FewShotExample
from tests.factories import build_config, make_conversation

DIM = DEFAULT_EMBEDDING_DIM


@pytest.fixture
def config():
    cfg = build_config()
    cfg.embedding.provider = "fake"
    cfg.embedding.model = "fake-embedding"
    cfg.embedding.dim = DIM
    cfg.training.few_shot_min_similarity = 0.0
    cfg.training.few_shot_top_k = 2
    return cfg


@pytest.fixture
def provider():
    return FakeEmbeddingProvider(dim=DIM, model="fake-embedding")


async def add_example(session, provider, config, user_text, reply_text, *, active=True, model=None):
    result = await provider.embed([user_text], config.embedding.task_type_document)
    example = FewShotExample(
        workspace_id=1,
        user_text=user_text,
        reply_text=reply_text,
        tags=[],
        is_active=active,
        model=model or config.embedding.model,
        dim=DIM,
        embedding=result.vectors[0],
        text_hash=f"hash-{user_text}",
    )
    session.add(example)
    await session.flush()
    return example


async def turn_pair(session, channel, question: str, answer: str) -> Message:
    """A customer question followed by the bot reply that got it wrong."""
    conversation = await make_conversation(session, channel)
    session.add(Message(workspace_id=1, conversation_id=conversation.id, role=ROLE_USER, content=question))
    await session.flush()
    reply = Message(
        workspace_id=1, conversation_id=conversation.id, role=ROLE_ASSISTANT, content=answer
    )
    session.add(reply)
    await session.flush()
    return reply


# --- learning from a correction ----------------------------------------------


async def test_correction_pairs_the_reply_with_the_question_before_it(
    session, seeded, config, provider
):
    reply = await turn_pair(session, seeded["channel"], "shop có giao hàng không", "Dạ không ạ.")

    example = await create_from_correction(
        session,
        provider,
        config,
        reply,
        corrected_text="Dạ bên em có giao toàn quốc ạ.",
        tags=["giao hàng"],
        created_by=seeded["admin"].id,
    )

    assert example is not None
    assert example.user_text == "shop có giao hàng không"
    assert example.reply_text == "Dạ bên em có giao toàn quốc ạ."
    # Off until a human arms it — one reviewer opinion is not a rule yet.
    assert example.is_active is False


async def test_a_reply_with_no_question_before_it_produces_no_example(
    session, seeded, config, provider
):
    """The opening greeting: nothing to retrieve it by, so nothing is stored."""
    conversation = await make_conversation(session, seeded["channel"])
    greeting = Message(
        workspace_id=1, conversation_id=conversation.id, role=ROLE_ASSISTANT, content="Dạ em chào ạ."
    )
    session.add(greeting)
    await session.flush()

    example = await create_from_correction(
        session, provider, config, greeting, corrected_text="Chào mình ạ.", tags=[], created_by=None
    )
    assert example is None


# --- selection ----------------------------------------------------------------


async def test_top_k_is_respected(session, seeded, config, provider):
    for index in range(5):
        await add_example(session, provider, config, f"câu hỏi số {index}", f"trả lời {index}")

    chosen = await select_relevant(session, provider, config, "câu hỏi số 1")
    assert len(chosen) == config.training.few_shot_top_k


async def test_inactive_examples_are_never_selected(session, seeded, config, provider):
    await add_example(session, provider, config, "chính sách đổi trả", "Dạ 7 ngày ạ.", active=False)

    assert await select_relevant(session, provider, config, "chính sách đổi trả") == []


async def test_an_example_embedded_by_another_model_is_skipped(session, seeded, config, provider):
    """A vector from a different model is not comparable and must not be ranked."""
    await add_example(
        session, provider, config, "bảo hành bao lâu", "Dạ 12 tháng ạ.", model="other-model"
    )

    assert await select_relevant(session, provider, config, "bảo hành bao lâu") == []


async def test_the_feature_switch_short_circuits_before_any_query(session, seeded, config, provider):
    await add_example(session, provider, config, "size 42 còn không", "Dạ còn ạ.")
    config.training.few_shot_enabled = False

    assert await select_relevant(session, provider, config, "size 42 còn không") == []


# --- the prompt block ---------------------------------------------------------


async def test_examples_are_dropped_whole_when_the_budget_is_tight(
    session, seeded, config, provider
):
    examples = [
        await add_example(session, provider, config, f"hỏi {i}", "x" * 200) for i in range(3)
    ]

    assert fit_examples(examples, 0) == []
    assert len(fit_examples(examples, 600)) < 3
    block = format_few_shot_block(fit_examples(examples, 600))
    # Whatever survived is complete: no half example ever reaches the model.
    assert block.count("Trả lời đúng:") == block.count("- Khách:")


async def test_the_block_reaches_the_prompt_above_the_catalogue(session, seeded, config, provider):
    example = await add_example(
        session, provider, config, "shop có ship không", "Dạ bên em ship toàn quốc ạ."
    )
    turn = await context_builder.build_turn_context(session, config, "shop có ship không")

    assert turn.few_shot_count == 1
    assert example.reply_text in turn.few_shot_block
    prompt = context_builder.build_user_prompt(
        "shop có ship không", "KHỐI CATALOG", None, turn.few_shot_block
    )
    assert prompt.index(example.reply_text) < prompt.index("KHỐI CATALOG")


async def test_no_block_is_built_when_the_switch_is_off(session, seeded, config, provider):
    await add_example(session, provider, config, "shop có ship không", "Dạ có ạ.")
    config.training.few_shot_enabled = False

    turn = await context_builder.build_turn_context(session, config, "shop có ship không")
    assert turn.few_shot_block == ""
