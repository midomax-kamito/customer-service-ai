/**
 * Draft vs published, path by path, with the dangerous paths called out.
 *
 * The list comes from the backend's own diff (`/api/admin/config/diff`), and so
 * does `protected_paths` — the SPA does not decide what counts as risky. That
 * matters because the publish gate is enforced server-side (C4): an editor who
 * hides this component still cannot publish a change to
 * `payment.account_number`.
 *
 * Rendering the values as JSON is deliberate. A prompt is a multi-line string
 * and a price sheet is an object; showing them raw is the only way an operator
 * can see that a trailing newline or a nested key changed.
 */

import type { DiffEntry } from "../lib/types";
import { Badge, Banner } from "./ui-primitives";

function preview(value: unknown): string {
  if (value === undefined) return "(không có)";
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

type Props = {
  changes: DiffEntry[];
  protectedPaths: string[];
};

export function DiffView({ changes, protectedPaths }: Props) {
  const risky = new Set(protectedPaths);

  if (changes.length === 0) {
    return <p className="text-sm text-slate-500">Draft không khác bản đang chạy.</p>;
  }

  return (
    <div className="space-y-3">
      {risky.size > 0 && (
        <Banner tone="warning">
          <strong>{risky.size} thay đổi rủi ro cao.</strong> Những mục này đổi hành vi thanh toán,
          model hoặc đơn giá — cần quyền admin và một bước xác nhận nữa khi publish.
        </Banner>
      )}

      <ul className="space-y-2">
        {changes.map((change) => {
          const isRisky = risky.has(change.path);
          return (
            <li
              key={change.path}
              className={`rounded-md border p-3 ${
                isRisky ? "border-amber-300 bg-amber-50" : "border-slate-200 bg-white"
              }`}
            >
              <div className="mb-2 flex items-center gap-2">
                <code className="text-sm font-medium text-slate-800">{change.path}</code>
                {isRisky && <Badge tone="amber">rủi ro cao</Badge>}
              </div>

              <div className="grid gap-2 md:grid-cols-2">
                <div>
                  <div className="mb-1 text-xs uppercase text-slate-500">Đang chạy</div>
                  <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-slate-100 p-2 text-xs text-slate-700">
                    {preview(change.old)}
                  </pre>
                </div>
                <div>
                  <div className="mb-1 text-xs uppercase text-slate-500">Draft</div>
                  <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-emerald-50 p-2 text-xs text-emerald-900">
                    {preview(change.new)}
                  </pre>
                </div>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
