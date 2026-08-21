"""Config sections owned by Phase 05: inbound channels and human handoff.

Split out of `sections.py`, which was already past the 200-line ceiling. The two
sections live together because they are one story: a channel decides HOW a
conversation reaches a human, and `handoff` decides WHEN.

Every value verified against Meta's live documentation on 2026-08-21 before
being written down — see
`plans/reports/verify-260821-1528-meta-graph-tags-conversation-routing.md`.
"""

from pydantic import Field, field_validator

from src.config.section_base import SectionModel

# How a channel actually transfers the thread to a human.
HANDOFF_NOTIFY_ONLY = "notify_only"
HANDOFF_HANDOVER_PROTOCOL = "handover_protocol"
HANDOFF_CONVERSATION_ROUTING = "conversation_routing"

NOTIFIER_TELEGRAM = "telegram"


class NotifyTarget(SectionModel):
    """One place to tell a human the bot stepped aside.

    `{type, target}` rather than a bare string so adding email or Zalo later is a
    new `Notifier` module plus a config row, not a parsing change everywhere.
    """

    type: str = Field(min_length=1, max_length=32)
    target: str = Field(min_length=1, max_length=200)
    enabled: bool = True


class HandoffConfig(SectionModel):
    enabled: bool = True
    notify_targets: list[NotifyTarget] = Field(default_factory=list)
    web_widget_ask_phone: bool = True

    # M21 — the mechanism columns land here, after verification, not in 0001.
    #
    # Messenger still supports the Handover Protocol, so it defaults to actually
    # transferring the thread. Instagram does NOT for new apps (Conversation
    # Routing replaced it, and Meta does not allow switching back), and the extra
    # scope it needs could not be confirmed from Meta's own docs — so Instagram
    # defaults to the tier that always works: bot goes quiet, staff answer in
    # Business Suite. Flip it to `conversation_routing` once the scope is granted.
    messenger_mechanism: str = Field(
        HANDOFF_HANDOVER_PROTOCOL, pattern="^(notify_only|handover_protocol)$"
    )
    instagram_mechanism: str = Field(
        HANDOFF_NOTIFY_ONLY, pattern="^(notify_only|conversation_routing)$"
    )
    # App id that receives the thread. This value circulates widely as the Page
    # Inbox app but is NOT in Meta's own reference (their handover page returned
    # HTTP 500 on 2026-08-21), which is exactly why it is config: the admin
    # screen reads `GET /me/secondary_receivers` off the live Page to confirm it.
    messenger_takeover_app_id: str = Field("263902037430900", max_length=32)
    # Passed as `metadata` on pass_thread_control so whoever picks the thread up
    # in Business Suite can see why the bot let go.
    takeover_metadata_template: str = "handoff:{reason}"
    # What the customer is told when a message cannot be delivered at all
    # (outside the 24h window with no usable tag). Config, because it is the
    # shop's voice.
    notify_message_template: str = (
        "🔔 Cần hỗ trợ: hội thoại {conversation_id} trên kênh {channel_type}.\n"
        "Lý do: {reason}\n"
        "Khách: {customer}"
    )

    @field_validator("notify_targets", mode="before")
    @classmethod
    def _coerce_targets(cls, value: object) -> object:
        """Accept the pre-Phase-05 shape (`["telegram:123"]`) as well as objects.

        Config payloads are stored data. A published row written against the old
        `list[str]` field must keep loading, or the app stops booting on deploy —
        the same rule that shaped `payment.qr_template`.
        """
        if not isinstance(value, list):
            return value
        coerced: list[object] = []
        for item in value:
            if isinstance(item, str):
                kind, _, target = item.partition(":")
                coerced.append({"type": kind or NOTIFIER_TELEGRAM, "target": target or item})
            else:
                coerced.append(item)
        return coerced


class ChannelsConfig(SectionModel):
    """Meta plumbing. Nothing here is a secret — tokens stay in the environment
    or in `channel.credentials_encrypted`."""

    # v26.0 shipped 2026-07-29; v25.0 runs until 2028-07-29 and has had time to
    # settle. Bumping it is a config publish, not a deploy.
    meta_api_version: str = Field("v25.0", pattern=r"^v\d+\.\d+$")
    # Instagram accounts linked to a Facebook Page are served from
    # graph.facebook.com with the page token. Instagram-Login apps use
    # graph.instagram.com instead, which is why the host is a separate knob.
    meta_graph_base: str = "https://graph.facebook.com"
    instagram_graph_base: str = "https://graph.facebook.com"

    send_timeout_seconds: int = Field(20, ge=1, le=120)
    send_max_attempts: int = Field(3, ge=1, le=10)
    send_retry_backoff_seconds: float = Field(1.5, gt=0, le=60)

    # VERIFIED 2026-08-21: `CONFIRMED_EVENT_UPDATE`, `ACCOUNT_UPDATE` and
    # `POST_PURCHASE_UPDATE` return error code 100 as of 2026-04-27. Only
    # `HUMAN_AGENT` (7 days) survives, and it is for a human writing the reply —
    # not for the bot. So the default is EMPTY: outside the 24h window nothing
    # goes out, and the conversation is handed to staff instead. Adding a tag
    # here is an explicit policy decision by the shop.
    allowed_message_tags: list[str] = Field(default_factory=list)
    messaging_window_hours: int = Field(24, ge=1, le=168)

    # Stickers, voice notes and video get a canned line rather than a model call.
    unsupported_message_reply: str = (
        "Dạ em chưa xem được nội dung này, mình nhắn giúp em bằng chữ nha 🙏"
    )
    # A message longer than `limits.max_message_chars` is truncated for the model
    # rather than dropped; this line tells the customer why.
    too_long_message_reply: str = (
        "Dạ tin nhắn hơi dài, mình chia nhỏ giúp em để em trả lời cho đúng nha."
    )
    typing_indicator_enabled: bool = True

    # Webhook fields the admin screen subscribes the Page to. Deliberately does
    # NOT include `message_echoes`: the parser drops echoes anyway, and not
    # asking for them is one fewer chance to build a bot that answers itself.
    webhook_subscribe_fields: list[str] = Field(
        default_factory=lambda: ["messages", "messaging_postbacks"]
    )
    # Warn on the channels screen this many days before a page token expires.
    token_expiry_warning_days: int = Field(14, ge=1, le=180)

    # H10 recovery sweep: a customer message with no answer after this long gets
    # re-enqueued, which is what makes a dead worker survivable.
    unanswered_after_minutes: int = Field(5, ge=1, le=1440)
    unanswered_lookback_hours: int = Field(24, ge=1, le=168)
    unanswered_max_per_run: int = Field(50, ge=1, le=1000)
