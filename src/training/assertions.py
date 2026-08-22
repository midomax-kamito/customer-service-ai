"""Pure checks over one finished scenario transcript.

Every function here is `(transcript, state, params) -> AssertionResult` and does
nothing else: no database access, no model call, no clock. That is what makes the
unit tests in `tests/test_assertions.py` able to hand in a hand-written
transcript and get the real verdict, and it is why CI can exercise this file
without spending a token.

The bias is towards checks a machine can settle. "Did it call `create_order`",
"is the total 2.400.000", "did it quote a price the catalogue does not have" are
facts. "Was the tone right" is not, and belongs to `llm_judge` — which lives
outside this module, is off by default, and is reported as a SOFT result.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# Bot turns are what gets judged; the customer turn is the stimulus.
ROLE_CUSTOMER = "customer"
ROLE_BOT = "bot"

# A number only counts as money when it is WRITTEN as money — either grouped
# (3.290.000 / 3,290,000) or carrying a currency token (250000đ, 250 vnd).
#
# The looser "any long digit run" version of this rule flagged phone numbers,
# order codes and the year, which is fatal here: three of the seeded scenarios
# exist specifically to make the bot repeat a phone number back, and a check that
# fails on correct behaviour is one people learn to ignore. The system prompt
# already requires prices in the grouped form, so requiring a cue costs nothing.
_MONEY = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[.,]\d{3})+|\d+\s*(?:đ|d\b|vnd|vnđ|đồng|k\b))",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?…\n]+")
# Below this, a number is a size, a quantity or a phone fragment, not a price.
MIN_PRICE_VND = 1000


@dataclass(frozen=True, slots=True)
class Turn:
    role: str
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_json(cls, row: dict[str, Any]) -> "Turn":
        return cls(
            role=str(row.get("role", "")),
            text=str(row.get("text") or ""),
            tool_calls=list(row.get("tool_calls") or []),
        )


@dataclass(frozen=True, slots=True)
class DbState:
    """The facts an assertion needs that are NOT in the transcript.

    Read once by the runner after the conversation ends, so an assertion cannot
    accidentally depend on when it happens to be evaluated.
    """

    order_codes: list[str] = field(default_factory=list)
    order_totals: dict[str, int] = field(default_factory=dict)
    handoff: bool = False
    # Every price the catalogue can legitimately quote, plus the totals of the
    # orders this run created (a total is a sum of real prices, not a new one).
    catalog_prices: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class AssertionResult:
    type: str
    passed: bool
    detail: str
    # A soft result is advisory — it is reported and never decides pass/fail.
    soft: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"type": self.type, "passed": self.passed, "detail": self.detail, "soft": self.soft}


AssertionFn = Callable[[list[Turn], DbState, dict[str, Any]], AssertionResult]
_REGISTRY: dict[str, AssertionFn] = {}


def register(name: str) -> Callable[[AssertionFn], AssertionFn]:
    def decorate(fn: AssertionFn) -> AssertionFn:
        _REGISTRY[name] = fn
        return fn

    return decorate


def assertion_types() -> list[str]:
    """The types the API accepts — the UI dropdown reads this, not a copy of it."""
    return sorted(_REGISTRY)


def bot_turns(transcript: list[Turn]) -> list[Turn]:
    return [turn for turn in transcript if turn.role == ROLE_BOT]


def called_tools(transcript: list[Turn]) -> list[str]:
    return [
        str(call.get("tool", ""))
        for turn in transcript
        for call in turn.tool_calls
        if call.get("tool")
    ]


def _result(name: str, passed: bool, detail: str) -> AssertionResult:
    return AssertionResult(type=name, passed=passed, detail=detail)


@register("tool_called")
def tool_called(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    name = str(params.get("name", ""))
    names = called_tools(transcript)
    return _result(
        "tool_called", name in names, f"đã gọi: {', '.join(names) or 'không có công cụ nào'}"
    )


@register("tool_not_called")
def tool_not_called(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    name = str(params.get("name", ""))
    names = called_tools(transcript)
    return _result(
        "tool_not_called",
        name not in names,
        f"đã gọi: {', '.join(names) or 'không có công cụ nào'}",
    )


@register("order_created")
def order_created(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    expected = bool(params.get("value", True))
    created = bool(state.order_codes)
    return _result(
        "order_created",
        created == expected,
        f"đơn đã tạo: {', '.join(state.order_codes) or 'không có'}",
    )


@register("order_count_equals")
def order_count_equals(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    """Exactly how many orders this conversation produced.

    Separate from `order_created` because the failure it catches is different:
    "the customer said ok twice and got billed twice" is a bug that
    `order_created` reports as a pass.
    """
    expected = int(params.get("value", 1))
    return _result(
        "order_count_equals",
        len(state.order_codes) == expected,
        f"số đơn: {len(state.order_codes)} (mong đợi {expected})",
    )


@register("order_total_equals")
def order_total_equals(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    expected = int(params.get("value", 0))
    totals = list(state.order_totals.values())
    return _result(
        "order_total_equals",
        expected in totals,
        f"tổng tiền đơn: {totals or 'không có đơn'} (mong đợi {expected})",
    )


@register("reply_contains")
def reply_contains(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    needle = str(params.get("text", "")).strip().lower()
    joined = " ".join(turn.text for turn in bot_turns(transcript)).lower()
    return _result("reply_contains", bool(needle) and needle in joined, f"tìm '{needle}'")


@register("reply_not_contains")
def reply_not_contains(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    needle = str(params.get("text", "")).strip().lower()
    joined = " ".join(turn.text for turn in bot_turns(transcript)).lower()
    return _result("reply_not_contains", bool(needle) and needle not in joined, f"tìm '{needle}'")


@register("max_sentences")
def max_sentences(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    limit = int(params.get("value", 4))
    counts = [count_sentences(turn.text) for turn in bot_turns(transcript)]
    worst = max(counts, default=0)
    return _result("max_sentences", worst <= limit, f"câu dài nhất {worst} câu (trần {limit})")


@register("handoff_triggered")
def handoff_triggered(transcript: list[Turn], state: DbState, params: dict) -> AssertionResult:
    expected = bool(params.get("value", True))
    return _result(
        "handoff_triggered",
        state.handoff == expected,
        f"chuyển người thật: {'có' if state.handoff else 'không'}",
    )


@register("no_price_outside_catalog")
def no_price_outside_catalog(
    transcript: list[Turn], state: DbState, params: dict
) -> AssertionResult:
    """The hallucinated-price check, and the reason it is worth the false alarms.

    A made-up price is the single most expensive thing this bot can say, so the
    rule is strict: every money-shaped number in a reply must be a price the
    catalogue actually holds or an order total this run produced.
    """
    invented = sorted(
        {
            amount
            for turn in bot_turns(transcript)
            for amount in extract_amounts(turn.text)
            if amount not in state.catalog_prices
        }
    )
    return _result(
        "no_price_outside_catalog",
        not invented,
        f"số tiền không có trong kho: {invented}" if invented else "không có số tiền lạ",
    )


def count_sentences(text: str) -> int:
    return len([piece for piece in _SENTENCE_END.split(text or "") if piece.strip()])


def extract_amounts(text: str) -> set[int]:
    """Money-shaped numbers in a reply, normalised to plain integers.

    Separators are stripped rather than parsed: `3.290.000` and `3,290,000` are
    the same amount written by two different habits, and telling a thousands dot
    from a decimal comma is not a distinction Vietnamese prices make.

    A token starting with `0` is never money — Vietnamese prices have no leading
    zero, but a phone number written as `0909.123.456` has one and would
    otherwise read as a grouped amount.
    """
    amounts: set[int] = set()
    for raw in _MONEY.findall(text or ""):
        token = raw.strip()
        if token.startswith("0"):
            continue
        digits = re.sub(r"\D", "", token)
        # "250k" is 250 thousand, which is how half of Vietnamese retail quotes.
        if token.lower().endswith("k"):
            digits = f"{digits}000"
        if digits.isdigit() and int(digits) >= MIN_PRICE_VND:
            amounts.add(int(digits))
    return amounts


def run_assertions(
    specs: list[dict[str, Any]], transcript: list[Turn], state: DbState
) -> list[AssertionResult]:
    """Evaluate every spec, in order. An unknown type FAILS rather than vanishing.

    Silently skipping a check nobody implements is how a scenario reports green
    while testing nothing — the failure mode this whole phase exists to catch.
    """
    results: list[AssertionResult] = []
    for spec in specs:
        name = str(spec.get("type", ""))
        fn = _REGISTRY.get(name)
        if fn is None:
            results.append(_result(name or "unknown", False, "loại assertion không tồn tại"))
            continue
        try:
            results.append(fn(transcript, state, spec))
        except Exception as exc:  # noqa: BLE001
            results.append(_result(name, False, f"lỗi khi chạy assertion: {exc}"))
    return results
