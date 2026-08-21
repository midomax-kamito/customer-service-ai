"""The cheap exits, and proof they cost nothing.

Every guard here exists to avoid a model call, so the assertions check the
ACTION taken rather than the wording of the reply — the wording is config.
"""

from src.agent.guards import (
    ACTION_CONTINUE,
    ACTION_HANDOFF,
    ACTION_SILENT,
    ACTION_TEMPLATE,
    is_smalltalk,
    matches_keyword,
    run_guards,
    strip_accents,
)
from src.channels.conversation_models import STATUS_HANDOFF_PENDING
from src.channels.handoff_models import TRIGGER_BUDGET, TRIGGER_KEYWORD, TRIGGER_MAX_REPLIES
from src.core.time_utils import local_date
from src.usage.models import ChannelDailyUsage
from tests.factories import build_config, make_conversation


def test_accents_are_stripped_for_keyword_matching():
    assert strip_accents("Cho gặp nhân viên") == "cho gap nhan vien"


def test_keyword_matches_without_diacritics():
    """Customers type without accents constantly."""
    keywords = ["gặp nhân viên", "khiếu nại"]
    assert matches_keyword("cho toi gap nhan vien di", keywords) == "gặp nhân viên"
    assert matches_keyword("CHO GẶP NHÂN VIÊN", keywords) == "gặp nhân viên"
    assert matches_keyword("tôi muốn mua giày", keywords) is None


def test_smalltalk_is_conservative():
    """A false positive answers a real question with a canned line."""
    config = build_config()
    assert is_smalltalk("hi shop", config)
    assert is_smalltalk("cảm ơn em", config)
    assert not is_smalltalk("shop có giày pickleball size 42 không em", config)
    assert not is_smalltalk("em ơi cho hỏi giá đôi giày kia bao nhiêu", config)


async def test_handed_off_conversation_gets_no_reply(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    conversation.status = STATUS_HANDOFF_PENDING
    await session.flush()

    verdict = await run_guards(session, build_config(), conversation, "còn hàng không em")
    assert verdict.action == ACTION_SILENT


async def test_keyword_triggers_handoff_before_anything_else(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    verdict = await run_guards(
        session, build_config(), conversation, "cho gặp nhân viên giúp em"
    )
    assert verdict.action == ACTION_HANDOFF
    assert verdict.triggered_by == TRIGGER_KEYWORD


async def test_smalltalk_answers_from_a_template(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    verdict = await run_guards(session, build_config(), conversation, "hi shop")
    assert verdict.action == ACTION_TEMPLATE
    assert verdict.reply


async def test_smalltalk_can_be_switched_off(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.token_saving.smalltalk_enabled = False
    verdict = await run_guards(session, config, conversation, "hi shop")
    assert verdict.action == ACTION_CONTINUE


async def test_reply_cap_hands_over(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.token_saving.max_bot_replies = 2
    conversation.bot_reply_count = 2
    await session.flush()

    verdict = await run_guards(session, config, conversation, "còn hàng không em")
    assert verdict.action == ACTION_HANDOFF
    assert verdict.triggered_by == TRIGGER_MAX_REPLIES


async def test_under_the_reply_cap_continues(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.token_saving.max_bot_replies = 2
    conversation.bot_reply_count = 1
    await session.flush()

    verdict = await run_guards(session, config, conversation, "còn hàng không em")
    assert verdict.action == ACTION_CONTINUE


async def _spend(session, config, channel, tokens):
    session.add(
        ChannelDailyUsage(
            workspace_id=1,
            channel_id=channel.id,
            usage_date=local_date(tz_name=config.general.timezone),
            tokens_in=tokens,
            tokens_out=0,
        )
    )
    await session.flush()


async def test_budget_exhaustion_hands_over(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.budget.daily_token_budget_default = 1000
    await _spend(session, config, seeded["channel"], 1000)

    verdict = await run_guards(session, config, conversation, "còn hàng không em")
    assert verdict.action == ACTION_HANDOFF
    assert verdict.triggered_by == TRIGGER_BUDGET


async def test_budget_action_block_goes_silent(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.budget.daily_token_budget_default = 1000
    config.budget.over_budget_action = "block"
    await _spend(session, config, seeded["channel"], 5000)

    verdict = await run_guards(session, config, conversation, "còn hàng không em")
    assert verdict.action == ACTION_SILENT


async def test_budget_action_continue_keeps_answering(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.budget.daily_token_budget_default = 1000
    config.budget.over_budget_action = "continue"
    await _spend(session, config, seeded["channel"], 5000)

    verdict = await run_guards(session, config, conversation, "còn hàng không em")
    assert verdict.action == ACTION_CONTINUE


async def test_zero_budget_means_no_ceiling_not_silence(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.budget.daily_token_budget_default = 0
    await _spend(session, config, seeded["channel"], 5_000_000)

    verdict = await run_guards(session, config, conversation, "còn hàng không em")
    assert verdict.action == ACTION_CONTINUE


async def test_sandbox_conversation_uses_the_sandbox_budget(session, seeded):
    """C2: a runaway preview must not silence the bot for real customers."""
    from tests.factories import make_sandbox_channel

    sandbox_channel = await make_sandbox_channel(session)
    preview = await make_conversation(session, sandbox_channel, is_sandbox=True)
    config = build_config()
    config.budget.daily_token_budget_default = 10_000_000
    config.budget.sandbox_daily_token_budget = 100
    await _spend(session, config, sandbox_channel, 500)

    verdict = await run_guards(session, config, preview, "còn hàng không em")
    assert verdict.action == ACTION_HANDOFF
    assert verdict.triggered_by == TRIGGER_BUDGET
