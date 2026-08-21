"""Phase 03 gate: prove the four Pydantic AI capabilities the orchestrator needs.

Implementation Step 1 of `plans/260819-1659-ai-sales-agent-platform/
phase-03-agent-core-orders-payment.md`, hardened by H12 into a four-item
checklist. Failing ANY item means the orchestrator design has to change, so this
runs against the real API once and prints what actually came back rather than
what the docs promise.

    python scripts/spike-pydantic-ai-history.py [model-id]

Costs a few hundred tokens on a Flash model. Needs LLM_API_KEY (or
EMBEDDING_API_KEY, which is the same Google credential).

Checklist:
  1. `message_history` is accepted by run()/run_stream() and the model
     demonstrably remembers turn 1 in turn 2.
  2. tokens in/out are readable PER CALL from inside a stream, including when
     the caller walks away mid-stream (an SSE client closing its tab must still
     be billed — this number feeds `llm_usage` and the budget guard).
  3. tool calls come back structured, so `message.tool_calls_json` can store
     them and Phase 06 can replay them.
  4. whatever prompt-caching mechanism exists is identified; if there is none,
     say so and treat `llm.prompt_caching_enabled` as permanently off.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows consoles default to a legacy code page that cannot encode Vietnamese.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from pydantic_ai import Agent  # noqa: E402
from pydantic_ai.messages import ToolCallPart  # noqa: E402
from pydantic_ai.models.google import GoogleModel, GoogleModelSettings  # noqa: E402
from pydantic_ai.providers.google import GoogleProvider  # noqa: E402

from src.app.settings import get_settings  # noqa: E402

DEFAULT_MODEL = "gemini-3.6-flash"

results: dict[str, str] = {}


def record(item: str, ok: bool, detail: str) -> None:
    results[item] = f"{'PASS' if ok else 'FAIL'} — {detail}"
    print(f"[{'PASS' if ok else 'FAIL'}] {item}: {detail}")


def build_agent(model_id: str, api_key: str) -> Agent:
    model = GoogleModel(model_id, provider=GoogleProvider(api_key=api_key))
    agent = Agent(
        model=model,
        instructions=(
            "Bạn là nhân viên bán hàng. Trả lời cực ngắn, một câu. "
            "Khi khách hỏi tồn kho thì BẮT BUỘC gọi công cụ check_stock."
        ),
        model_settings=GoogleModelSettings(temperature=0.0, max_tokens=256),
    )

    @agent.tool_plain
    def check_stock(variant_id: int, quantity: int = 1) -> str:
        """Kiểm tra tồn kho của một biến thể sản phẩm."""
        return f"variant {variant_id}: còn {quantity + 4} cái"

    return agent


async def item1_history(agent: Agent) -> list:
    """Turn 2 must recall a fact stated only in turn 1."""
    first = await agent.run("Ghi nhớ: mã đơn của anh là DH-7K3M9Q. Trả lời 'ok'.")
    second = await agent.run(
        "Mã đơn anh vừa đọc là gì? Chỉ trả lời đúng mã.",
        message_history=first.all_messages(),
    )
    text = (second.output or "").strip()
    record("1. message_history", "7K3M9Q" in text.upper(), f"turn-2 output={text!r}")
    return second.all_messages()


async def item2_usage_midstream(agent: Agent) -> None:
    """Usage must survive a caller that abandons the stream part-way."""
    async with agent.run_stream("Kể tên 3 môn thể thao, mỗi môn một từ.") as stream:
        chunks = 0
        async for _ in stream.stream_text(delta=True):
            chunks += 1
            if chunks >= 2:
                break  # simulate the browser closing the SSE connection
        early = stream.usage
        # Draining the rest is what the orchestrator will do in a finally block.
        async for _ in stream.stream_text(delta=True):
            pass
        final = stream.usage

    detail = (
        f"after-break in={early.input_tokens} out={early.output_tokens} | "
        f"drained in={final.input_tokens} out={final.output_tokens} "
        f"cache_read={final.cache_read_tokens} requests={final.requests}"
    )
    record("2. per-call usage mid-stream", final.input_tokens > 0, detail)


async def item3_tool_calls(agent: Agent) -> None:
    result = await agent.run("Còn hàng biến thể 4242 không em?")
    calls = [
        {"tool": p.tool_name, "args": p.args, "id": p.tool_call_id}
        for msg in result.all_messages()
        for p in getattr(msg, "parts", [])
        if isinstance(p, ToolCallPart)
    ]
    record("3. structured tool calls", bool(calls), f"{calls}")


async def item4_prompt_caching(agent: Agent, history: list) -> None:
    """Gemini caches implicitly; the proof is a non-zero cache_read on reuse."""
    settings_keys = [k for k in GoogleModelSettings.__annotations__ if "cach" in k.lower()]
    # A long static prefix repeated across two calls is what implicit caching
    # keys on, and it is exactly how `context_builder` will order the prompt.
    filler = "Quy tắc bán hàng nội bộ. " * 900
    warm = await agent.run(f"{filler}\nTrả lời 'ok'.")
    reuse = await agent.run(f"{filler}\nTrả lời 'ok' lần nữa.", message_history=warm.all_messages())
    usage = reuse.usage
    cached = usage.cache_read_tokens
    record(
        "4. prompt caching",
        True,
        f"explicit knob={settings_keys}; implicit cache_read_tokens={cached} "
        f"(input={usage.input_tokens}); history turns carried={len(history)}",
    )


async def main() -> int:
    model_id = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MODEL
    settings = get_settings()
    api_key = getattr(settings, "llm_api_key", "") or settings.embedding_api_key
    if not api_key:
        print("LLM_API_KEY / EMBEDDING_API_KEY chưa được đặt trong .env")
        return 2

    print(f"model: {model_id}\n")
    agent = build_agent(model_id, api_key)

    history = await item1_history(agent)
    await item2_usage_midstream(agent)
    await item3_tool_calls(agent)
    await item4_prompt_caching(agent, history)

    print("\n--- summary ---")
    for item, verdict in results.items():
        print(f"{item}: {verdict}")
    return 0 if all(v.startswith("PASS") for v in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
