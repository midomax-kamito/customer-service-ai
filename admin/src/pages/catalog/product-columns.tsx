/**
 * Columns for the product table.
 *
 * `has_embedding` is shown because a product without one is invisible to the
 * bot's search no matter how well it is described — that is the column an
 * operator checks when the bot "does not know" a product that is clearly there.
 */

import type { Column } from "../../components/data-table";
import { Badge } from "../../components/ui-primitives";
import { formatDateTime, formatNumber } from "../../lib/format";
import type { ProductSummary } from "../../lib/types";

export function productColumns(timeZone: string): Column<ProductSummary>[] {
  return [
    {
      key: "title",
      header: "Sản phẩm",
      sortable: true,
      render: (row) => (
        <div className="flex items-center gap-2">
          {row.image_url && (
            <img
              src={row.image_url}
              alt=""
              loading="lazy"
              className="h-8 w-8 shrink-0 rounded object-cover"
            />
          )}
          <span className="min-w-0 truncate font-medium text-slate-800">{row.title}</span>
        </div>
      ),
    },
    { key: "vendor", header: "Thương hiệu", sortable: true, render: (row) => row.vendor || "—" },
    {
      key: "product_type",
      header: "Loại",
      sortable: true,
      render: (row) => row.product_type || "—",
    },
    {
      key: "variant_count",
      header: "Phiên bản",
      align: "right",
      render: (row) => formatNumber(row.variant_count),
    },
    {
      key: "is_active",
      header: "Trạng thái",
      render: (row) => (
        <div className="flex flex-wrap gap-1">
          <Badge tone={row.is_active ? "green" : "slate"}>
            {row.is_active ? "Đang bán" : "Ngừng bán"}
          </Badge>
          {!row.has_embedding && <Badge tone="amber">chưa embed</Badge>}
        </div>
      ),
    },
    {
      key: "synced_at",
      header: "Đồng bộ lúc",
      sortable: true,
      render: (row) => formatDateTime(row.synced_at, timeZone),
    },
  ];
}
