/**
 * Column definitions for the knowledge base table.
 *
 * The one that earns its own component: `chunk_count === 0` means the document
 * is saved but the bot cannot see it. Showing "0" would read as "no content";
 * showing a badge says what is actually wrong.
 */

import type { Column } from "../../components/data-table";
import { Badge, Button } from "../../components/ui-primitives";
import { formatDateTime, formatNumber } from "../../lib/format";
import type { KbDocumentSummary } from "../../lib/types";

const DISPLAY_TZ = "Asia/Ho_Chi_Minh";

export function documentColumns(
  onDelete: (row: KbDocumentSummary) => void,
): Column<KbDocumentSummary>[] {
  return [
    { key: "title", header: "Tiêu đề", sortable: true, render: (row) => row.title },
    {
      key: "is_active",
      header: "Trạng thái",
      sortable: true,
      render: (row) =>
        row.is_active ? <Badge tone="green">đang dùng</Badge> : <Badge>tạm tắt</Badge>,
    },
    {
      key: "chunks",
      header: "Chunk",
      align: "right",
      render: (row) =>
        row.chunk_count === 0 ? (
          <Badge tone="amber">chưa embed</Badge>
        ) : (
          formatNumber(row.chunk_count)
        ),
    },
    { key: "chars", header: "Ký tự", align: "right", render: (row) => formatNumber(row.chars) },
    {
      key: "updated_at",
      header: "Cập nhật",
      sortable: true,
      render: (row) => formatDateTime(row.updated_at, DISPLAY_TZ),
    },
    {
      key: "actions",
      header: "",
      align: "right",
      render: (row) => (
        <Button
          variant="danger"
          onClick={() => onDelete(row)}
          title="Xoá tài liệu và toàn bộ chunk của nó"
        >
          Xoá
        </Button>
      ),
    },
  ];
}
