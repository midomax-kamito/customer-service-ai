/**
 * A bar chart in ~70 lines of SVG, because the alternative is a charting library
 * for one screen.
 *
 * It renders whatever buckets the API returned — day, channel or purpose — and
 * computes nothing but pixel heights. The VND figures are already converted
 * server side, so the tallest bar is the most expensive bucket by definition and
 * the chart cannot disagree with the table beneath it.
 */

import { formatVnd, toNumber } from "../../lib/format";
import type { UsageBucket } from "../../lib/types";

type Props = { items: UsageBucket[] };

export function UsageChart({ items }: Props) {
  if (items.length === 0) {
    return <p className="text-sm text-slate-500">Chưa có dữ liệu trong khoảng đã chọn.</p>;
  }

  const values = items.map((item) => toNumber(item.cost_vnd));
  const peak = Math.max(...values, 1);

  return (
    <div className="overflow-x-auto">
      <div className="flex min-w-full items-end gap-2" style={{ height: 180 }}>
        {items.map((item, index) => {
          const value = values[index];
          const heightPercent = Math.max(2, (value / peak) * 100);
          return (
            <div
              key={item.label}
              className="flex min-w-14 flex-1 flex-col items-center justify-end gap-1"
              title={`${item.label}: ${formatVnd(value)} · ${item.calls} lượt gọi`}
            >
              <span className="text-[11px] text-slate-500">{formatVnd(value)}</span>
              <div
                className="w-full rounded-t bg-teal-600"
                style={{ height: `${heightPercent}%` }}
                role="img"
                aria-label={`${item.label}: ${formatVnd(value)}`}
              />
              <span className="max-w-full truncate text-[11px] text-slate-600">{item.label}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
