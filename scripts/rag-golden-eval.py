"""H14 — measure Vietnamese retrieval quality and calibrate `rag.min_similarity`.

    python scripts/rag-golden-eval.py [--threshold 0.0] [--top-k 5] [--no-shortcut]

What it answers:

1. **Hit-rate per query category.** Accented, unaccented, SKU and colloquial
   queries fail for different reasons, so one blended number would hide the
   problem. The gate in the phase plan is >= 90% accented and >= 80% unaccented.
2. **What `min_similarity` should be.** The threshold is NOT to be chosen by
   intuition. This prints the score distribution of correct hits versus wrong
   ones; the right threshold is below the weakest correct hit and above the bulk
   of the wrong ones. Run with `--threshold 0.0` first to see the whole spread.

Needs EMBEDDING_API_KEY and a synced, embedded catalogue. It costs one embedding
per query (~35 calls, well under a cent) and is a manual step, never CI.
"""

import asyncio
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src.catalog.runtime import build_embedding_provider  # noqa: E402
from src.catalog.search_service import search_similar_products  # noqa: E402
from src.config.resolver import get_active_config  # noqa: E402
from src.core.db import SessionFactory, engine  # noqa: E402

GOLDEN_FILE = Path(__file__).with_name("rag-golden-queries.json")


def arg_value(flag: str, default):
    if flag in sys.argv:
        return type(default)(sys.argv[sys.argv.index(flag) + 1])
    return default


def is_hit(hits, expected: list[str]) -> bool:
    return any(any(needle.lower() in hit.title.lower() for needle in expected) for hit in hits)


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(fraction * (len(ordered) - 1)))
    return ordered[index]


async def main() -> int:
    threshold = arg_value("--threshold", 0.0)
    top_k = arg_value("--top-k", 5)
    use_shortcut = "--no-shortcut" not in sys.argv

    payload = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))
    queries = payload["queries"]

    async with SessionFactory() as session:
        config = await get_active_config(session)
        config.rag.exact_match_shortcut = use_shortcut
        provider = await build_embedding_provider(config)

        by_kind: dict[str, list[bool]] = defaultdict(list)
        hit_scores: list[float] = []
        miss_scores: list[float] = []
        failures: list[str] = []

        for entry in queries:
            hits = await search_similar_products(
                session,
                provider,
                config,
                entry["q"],
                top_k=top_k,
                min_similarity=threshold,
            )
            hit = is_hit(hits, entry["expect_title_contains"])
            by_kind[entry["kind"]].append(hit)

            for candidate in hits:
                correct = any(
                    needle.lower() in candidate.title.lower()
                    for needle in entry["expect_title_contains"]
                )
                (hit_scores if correct else miss_scores).append(candidate.score)

            if not hit:
                top = hits[0].title if hits else "(không có kết quả)"
                failures.append(f"  [{entry['kind']}] {entry['q']!r} -> top1: {top}")

        await session.commit()

    print(f"Cấu hình: top_k={top_k}, min_similarity={threshold}, shortcut={use_shortcut}")
    print(f"Tổng số truy vấn: {len(queries)}\n")

    print("== Hit-rate theo nhóm ==")
    for kind, results in sorted(by_kind.items()):
        rate = sum(results) / len(results) * 100
        print(f"  {kind:<12} {sum(results):>2}/{len(results):<3} = {rate:5.1f}%")
    overall = sum(sum(v) for v in by_kind.values()) / len(queries) * 100
    print(f"  {'TỔNG':<12} {overall:5.1f}%\n")

    print("== Phân bố điểm (dùng để chọn min_similarity) ==")
    for label, scores in (("đúng", hit_scores), ("sai", miss_scores)):
        if not scores:
            print(f"  {label}: không có mẫu")
            continue
        print(
            f"  {label:<5} n={len(scores):<4} min={min(scores):.3f} "
            f"p10={percentile(scores, 0.10):.3f} median={statistics.median(scores):.3f} "
            f"p90={percentile(scores, 0.90):.3f} max={max(scores):.3f}"
        )
    if hit_scores and miss_scores:
        # A threshold just under the weakest correct hit keeps recall; how much
        # noise it also keeps is what the "sai" row above tells you.
        print(f"\n  Đề xuất min_similarity ~ {max(0.0, min(hit_scores) - 0.02):.2f}")
        print("  (dưới điểm thấp nhất của kết quả ĐÚNG; đối chiếu với phân bố SAI ở trên)")

    if failures:
        print(f"\n== {len(failures)} truy vấn trượt ==")
        print("\n".join(failures))

    await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
