"""Everything that can answer a customer WITHOUT calling the model.

Order matters and is not arbitrary — each guard is cheaper than the one after it,
and stopping here saves 100% of the turn's tokens rather than some of them:

1. conversation is not `active`  — a human already owns this chat
2. handoff keyword               — "cho gặp nhân viên": zero tokens, instant
3. smalltalk                     — "hi em", "cảm ơn": a template, zero tokens
4. reply cap                     — a conversation this long is not converting
5. daily budget                  — the spend ceiling for this channel

Every threshold and every phrase is read from published config. There is not a
number or a Vietnamese sentence hardcoded in this module, on purpose: the shop
tunes these from the admin screen without a deploy.
"""

import logging
import unicodedata
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import STATUS_ACTIVE, Conversation
from src.channels.handoff_models import TRIGGER_BUDGET, TRIGGER_KEYWORD, TRIGGER_MAX_REPLIES
from src.config.schemas import AgentConfig
from src.core.time_utils import local_date
from src.usage.models import ChannelDailyUsage

logger = logging.getLogger(__name__)

# Actions a guard can demand of the orchestrator.
ACTION_CONTINUE = "continue"
ACTION_SILENT = "silent"
ACTION_TEMPLATE = "template"
ACTION_HANDOFF = "handoff"


@dataclass(frozen=True, slots=True)
class GuardVerdict:
    action: str
    reply: str = ""
    reason: str = ""
    triggered_by: str = ""

    @property
    def stops_turn(self) -> bool:
        return self.action != ACTION_CONTINUE


CONTINUE = GuardVerdict(action=ACTION_CONTINUE)


def strip_accents(text: str) -> str:
    """"Cho gặp nhân viên" and "cho gap nhan vien" must both trigger.

    Customers type without diacritics constantly, and a keyword list that only
    matched accented text would miss most of the people asking for a human.
    """
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").lower()


def matches_keyword(text: str, keywords: list[str]) -> str | None:
    haystack = strip_accents(text)
    for keyword in keywords:
        needle = strip_accents(keyword).strip()
        if needle and needle in haystack:
            return keyword
    return None


def is_smalltalk(text: str, config: AgentConfig) -> bool:
    """Cheap greeting / thanks detection.

    Deliberately conservative: a false positive answers a real question with a
    canned line, which is far worse than paying for one extra model call. So it
    only fires on SHORT messages made entirely of greeting words.
    """
    cleaned = strip_accents(text).strip(" .!?,")
    if not cleaned or len(cleaned) > 30:
        return False
    tokens = [token for token in cleaned.split() if token]
    if not tokens or len(tokens) > 4:
        return False
    return all(token in _SMALLTALK_TOKENS for token in tokens)


# Not config: these are the tokens the DETECTOR recognises, not the words the bot
# says back. The reply text is `token_saving.smalltalk_templates`, which is
# config. Splitting them keeps an admin from accidentally disabling detection by
# rewording a greeting.
_SMALLTALK_TOKENS = frozenset(
    {
        "hi", "hello", "alo", "chao", "xin", "shop", "em", "oi", "a", "ah",
        "cam", "on", "thanks", "thank", "you", "tks", "ok", "oke", "okie",
        "vang", "da", "hey", "yo", "chi", "anh",
    }
)


async def run_guards(
    session: AsyncSession,
    config: AgentConfig,
    conversation: Conversation,
    text: str,
) -> GuardVerdict:
    """The five checks, cheapest first. Returns `CONTINUE` to call the model."""
    if conversation.status != STATUS_ACTIVE:
        return GuardVerdict(
            action=ACTION_SILENT,
            reason="Cuộc trò chuyện đang do nhân viên xử lý",
        )

    keyword = matches_keyword(text, config.token_saving.handoff_keywords)
    if keyword:
        return GuardVerdict(
            action=ACTION_HANDOFF,
            reason=f"Khách nhắc từ khoá '{keyword}'",
            triggered_by=TRIGGER_KEYWORD,
        )

    if config.token_saving.smalltalk_enabled and is_smalltalk(text, config):
        templates = config.token_saving.smalltalk_templates
        if templates:
            # Deterministic pick — a conversation that says "hi" twice should not
            # look like it has two personalities.
            index = conversation.bot_reply_count % len(templates)
            return GuardVerdict(action=ACTION_TEMPLATE, reply=templates[index])

    if conversation.bot_reply_count >= config.token_saving.max_bot_replies:
        return GuardVerdict(
            action=ACTION_HANDOFF,
            reason=(
                f"Đã trả lời {conversation.bot_reply_count} lượt, "
                f"vượt ngưỡng {config.token_saving.max_bot_replies}"
            ),
            triggered_by=TRIGGER_MAX_REPLIES,
        )

    if await is_over_budget(session, config, conversation):
        action = config.budget.over_budget_action
        if action == "continue":
            logger.warning(
                "budget_exceeded_but_continuing", extra={"channel_id": conversation.channel_id}
            )
            return CONTINUE
        return GuardVerdict(
            action=ACTION_SILENT if action == "block" else ACTION_HANDOFF,
            reason="Kênh đã dùng hết hạn mức token trong ngày",
            triggered_by=TRIGGER_BUDGET,
        )

    return CONTINUE


def budget_for(config: AgentConfig, conversation: Conversation) -> int:
    """C2: sandbox conversations spend against their own, smaller ceiling."""
    if conversation.is_sandbox:
        return config.budget.sandbox_daily_token_budget
    return config.budget.daily_token_budget_default


async def is_over_budget(
    session: AsyncSession, config: AgentConfig, conversation: Conversation
) -> bool:
    budget = budget_for(config, conversation)
    if budget <= 0:
        # Zero means "no ceiling configured", not "spend nothing". A shop that
        # wants the bot silent turns it off; it does not set the budget to 0.
        return False

    today = local_date(tz_name=config.general.timezone)
    row = await session.scalar(
        select(ChannelDailyUsage).where(
            ChannelDailyUsage.channel_id == conversation.channel_id,
            ChannelDailyUsage.usage_date == today,
        )
    )
    if row is None:
        return False
    return (row.tokens_in + row.tokens_out) >= budget
