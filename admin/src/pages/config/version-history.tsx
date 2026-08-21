/**
 * The version list under the config editor.
 *
 * Paged from the server like every other list in this app — `useConfigVersions`
 * passes `page` and `size` through to the API, and the buttons here only ask for
 * a different page.
 */

import { Badge, Button, Card } from "../../components/ui-primitives";
import { formatDateTime } from "../../lib/format";
import type { ConfigVersionSummary, Page } from "../../lib/types";

const DISPLAY_TZ = "Asia/Ho_Chi_Minh";

type Props = {
  data: Page<ConfigVersionSummary> | undefined;
  page: number;
  onPageChange: (page: number) => void;
  onSelect: (versionId: number) => void;
};

export function VersionHistory({ data, page, onPageChange, onSelect }: Props) {
  const hasMore = data ? page * data.size < data.total : false;

  return (
    <Card title="Lịch sử version">
      <ul className="divide-y divide-slate-100 text-sm">
        {(data?.items ?? []).map((item) => (
          <li key={item.id} className="flex items-center gap-3 py-2">
            <button
              type="button"
              className="font-medium text-teal-800 hover:underline"
              onClick={() => onSelect(item.id)}
            >
              v{item.version_no}
            </button>
            <Badge tone={item.status === "published" ? "green" : "slate"}>{item.status}</Badge>
            <span className="text-slate-600">{item.name ?? "—"}</span>
            <span className="ml-auto text-slate-500">
              {formatDateTime(item.published_at ?? item.updated_at, DISPLAY_TZ)}
            </span>
          </li>
        ))}
      </ul>

      {data && data.total > data.size && (
        <div className="mt-3 flex gap-2">
          <Button onClick={() => onPageChange(Math.max(1, page - 1))} disabled={page <= 1}>
            Trước
          </Button>
          <Button onClick={() => onPageChange(page + 1)} disabled={!hasMore}>
            Sau
          </Button>
        </div>
      )}
    </Card>
  );
}
