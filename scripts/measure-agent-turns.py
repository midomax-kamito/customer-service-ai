"""Measure what one real conversation actually costs and how fast it feels.

Implementation Step 22. Replaces the brainstorm's unverified "vài chục đồng một
lượt" with numbers from the live model against the live catalogue.

    python scripts/measure-agent-turns.py            # 10 scripted conversations
    python scripts/measure-agent-turns.py --limit 3

SPENDS REAL MONEY on the configured chat model — a few hundred đồng for the full
run at the rates verified on 2026-08-21, but it is a real API call, not a mock.

Two numbers matter:

* **TTFT** — time to the first streamed token. The phase target is < 2s. Measured
  from before the orchestrator is entered, so it INCLUDES the guard checks, the
  history load and the RAG embedding round trip, which is what the customer waits
  through.
* **Cost per turn** — read back out of `llm_usage`, so it is the same figure the
  dashboard will show rather than a separate calculation that could disagree.
"""

import argparse
import asyncio
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import select  # noqa: E402

from src.agent import orchestrator  # noqa: E402
from src.channels.conversation_models import Conversation  # noqa: E402
from src.channels.models import CHANNEL_PREVIEW, Channel  # noqa: E402
from src.config.resolver import get_active_config  # noqa: E402
from src.core.db import SessionFactory, engine  # noqa: E402
from src.usage.models import LlmUsage  # noqa: E402

# Ten openers a real customer of this shop would send. Deliberately varied: a
# vague one, a specific one, a price question, an out-of-catalogue one — an
# average over ten identical prompts would measure the cache, not the workload.
SCRIPTS = [
    "shop có giày pickleball nào không em",
    "em ơi cho hỏi váy tennis nữ giá bao nhiêu",
    "mình cần vợt pickleball cho người mới chơi, tầm 2 triệu đổ lại",
    "còn size 42 màu đen không em",
    "giày cầu lông với giày pickleball khác nhau sao em",
    "shop có bán xe đạp không",
    "cho mình xem mấy mẫu áo thể thao nam",
    "đôi giày kamito kia bao nhiêu tiền vậy",
    "em tư vấn giúp chị đồ tập gym với",
    "vợt nào bền mà nhẹ em ơi",
]


async def ensure_measurement_channel(session) -> Channel:
    """A `preview` channel, so this run's spend lands on the sandbox budget (C2)
    and cannot exhaust a real channel's daily allowance."""
    channel = await session.scalar(
        select(Channel).where(Channel.type == CHANNEL_PREVIEW).limit(1)
    )
    if channel is None:
        channel = Channel(workspace_id=1, type=CHANNEL_PREVIEW, name="Measurement")
        session.add(channel)
        await session.flush()
    return channel


async def run_one(session, config, channel, text: str) -> dict:
    conversation = Conversation(
        id=uuid.uuid4(),
        workspace_id=1,
        channel_id=channel.id,
        channel_type=channel.type,
        is_sandbox=True,
    )
    session.add(conversation)
    await session.flush()

    started = time.monotonic()
    ttft = None
    reply_chars = 0
    tools: list[str] = []

    async for event in orchestrator.handle_incoming_message(
        session, config, conversation, text
    ):
        if event.event == orchestrator.EVENT_TOKEN:
            if ttft is None:
                ttft = time.monotonic() - started
            reply_chars += len(event.data.get("delta", ""))
        elif event.event == orchestrator.EVENT_TOOL:
            tools.append(event.data.get("tool", "?"))

    total = time.monotonic() - started
    await session.commit()

    rows = (
        (
            await session.execute(
                select(LlmUsage).where(LlmUsage.conversation_id == conversation.id)
            )
        )
        .scalars()
        .all()
    )
    return {
        "text": text,
        "ttft": ttft,
        "total": total,
        "chars": reply_chars,
        "tools": tools,
        "tokens_in": sum(r.tokens_in for r in rows),
        "tokens_out": sum(r.tokens_out for r in rows),
        "cached": sum(r.cached_tokens for r in rows),
        "vnd": float(sum(r.cost_vnd or 0 for r in rows)),
    }


def summarise(results: list[dict]) -> None:
    measured = [r for r in results if r["ttft"] is not None]
    if not measured:
        print("Không lượt nào stream được token — kiểm tra LLM_API_KEY và config.llm.model")
        return

    ttfts = sorted(r["ttft"] for r in measured)
    print("\n--- tổng kết ---")
    print(f"số lượt đo:        {len(measured)}")
    print(f"TTFT trung vị:     {statistics.median(ttfts):.2f}s")
    print(f"TTFT p90:          {ttfts[int(len(ttfts) * 0.9) - 1]:.2f}s")
    print(f"TTFT nhanh/chậm:   {ttfts[0]:.2f}s / {ttfts[-1]:.2f}s")
    print(f"tổng thời gian tb: {statistics.mean(r['total'] for r in measured):.2f}s")
    print(f"token vào tb:      {statistics.mean(r['tokens_in'] for r in measured):.0f}")
    print(f"token ra tb:       {statistics.mean(r['tokens_out'] for r in measured):.0f}")
    print(f"token cache tb:    {statistics.mean(r['cached'] for r in measured):.0f}")
    print(f"chi phí tb/lượt:   {statistics.mean(r['vnd'] for r in measured):.2f}đ")
    print(f"chi phí cả run:    {sum(r['vnd'] for r in measured):.2f}đ")
    cached_turns = sum(1 for r in measured if r["cached"] > 0)
    print(f"lượt có cache hit: {cached_turns}/{len(measured)}")


def _apply_model_override(config, model_id: str | None):
    """In-memory only. Comparing models must not require eight config publishes,
    but the run still fails fast if the candidate has no published price (H12)."""
    if not model_id:
        return config
    if model_id not in config.pricing.models:
        raise SystemExit(
            f"pricing.models chưa có đơn giá cho '{model_id}' — thêm vào config trước khi đo"
        )
    config.llm.model = model_id
    return config


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=len(SCRIPTS))
    parser.add_argument(
        "--model",
        default=None,
        help="Đo một model khác mà không cần publish config (phải có giá trong pricing.models)",
    )
    args = parser.parse_args()

    async with SessionFactory() as session:
        config = _apply_model_override(await get_active_config(session), args.model)
        print(f"model: {config.llm.model}  |  provider: {config.llm.provider}")
        channel = await ensure_measurement_channel(session)
        await session.commit()

    results = []
    for text in SCRIPTS[: args.limit]:
        async with SessionFactory() as session:
            config = _apply_model_override(await get_active_config(session), args.model)
            channel = await ensure_measurement_channel(session)
            try:
                result = await run_one(session, config, channel, text)
            except Exception as exc:  # noqa: BLE001
                await session.rollback()
                print(f"  LỖI  {text[:40]!r}: {type(exc).__name__}: {exc}")
                continue
        results.append(result)
        print(
            f"  {result['ttft']:.2f}s ttft  {result['total']:.2f}s tổng  "
            f"{result['tokens_in']:>6} in  {result['tokens_out']:>5} out  "
            f"{result['vnd']:>7.2f}đ  tools={result['tools']}  {text[:38]}"
        )

    summarise(results)
    await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
