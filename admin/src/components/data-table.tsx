/**
 * A table that renders exactly the rows it was handed.
 *
 * There is no filtering, no sorting and no slicing in this component, and that
 * absence is the point. Sorting a column calls back so the OWNER can refetch
 * with a new `sort` parameter; the server decides the order. With 5.000 rows the
 * browser must never hold more than one page, which is the project rule this
 * component exists to make easy to follow.
 */

import type { ReactNode } from "react";

export type Column<T> = {
  key: string;
  header: string;
  /** Column is sortable when the API whitelists this key for `sort`. */
  sortable?: boolean;
  align?: "left" | "right";
  render: (row: T) => ReactNode;
};

type Props<T> = {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
  sort: string;
  onSortChange: (sort: string) => void;
  loading?: boolean;
  emptyText?: string;
  onRowClick?: (row: T) => void;
};

function nextSort(current: string, key: string): string {
  // asc -> desc -> asc. A third "unsorted" state reads as a bug to operators.
  return current === key ? `-${key}` : key;
}

function sortMarker(current: string, key: string): string {
  if (current === key) return " ↑";
  if (current === `-${key}`) return " ↓";
  return "";
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  sort,
  onSortChange,
  loading = false,
  emptyText = "Chưa có dữ liệu",
  onRowClick,
}: Props<T>) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-slate-200 bg-slate-50 text-left text-slate-600">
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={`px-3 py-2 font-medium ${column.align === "right" ? "text-right" : ""}`}
              >
                {column.sortable ? (
                  <button
                    type="button"
                    className="hover:text-slate-900"
                    onClick={() => onSortChange(nextSort(sort, column.key))}
                  >
                    {column.header}
                    {sortMarker(sort, column.key)}
                  </button>
                ) : (
                  column.header
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {loading && (
            <tr>
              <td colSpan={columns.length} className="px-3 py-6 text-center text-slate-500">
                Đang tải…
              </td>
            </tr>
          )}
          {!loading && rows.length === 0 && (
            <tr>
              <td colSpan={columns.length} className="px-3 py-6 text-center text-slate-500">
                {emptyText}
              </td>
            </tr>
          )}
          {!loading &&
            rows.map((row) => (
              <tr
                key={rowKey(row)}
                className={`border-b border-slate-100 last:border-0 ${
                  onRowClick ? "cursor-pointer hover:bg-slate-50" : ""
                }`}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
              >
                {columns.map((column) => (
                  <td
                    key={column.key}
                    className={`px-3 py-2 ${column.align === "right" ? "text-right" : ""}`}
                  >
                    {column.render(row)}
                  </td>
                ))}
              </tr>
            ))}
        </tbody>
      </table>
    </div>
  );
}
