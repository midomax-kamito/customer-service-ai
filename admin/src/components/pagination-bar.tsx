/**
 * Page controls. Every change is a new server request, never a client re-slice.
 *
 * `total` comes from the API's COUNT, so the page count shown here is the real
 * one — a table cannot claim "1 of 1" while the server holds 5.000 rows.
 */

const SIZE_CHOICES = [20, 50, 100];

type Props = {
  page: number;
  size: number;
  total: number;
  onPageChange: (page: number) => void;
  onSizeChange: (size: number) => void;
};

export function PaginationBar({ page, size, total, onPageChange, onSizeChange }: Props) {
  const pages = Math.max(1, Math.ceil(total / size));
  const first = total === 0 ? 0 : (page - 1) * size + 1;
  const last = Math.min(page * size, total);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm text-slate-600">
      <span>
        {first}–{last} trên {total} dòng
      </span>

      <div className="flex items-center gap-2">
        <label className="flex items-center gap-2">
          <span>Mỗi trang</span>
          <select
            className="rounded border border-slate-300 px-2 py-1"
            value={size}
            onChange={(event) => {
              // Changing the page size while deep in the list would land on a
              // page that may not exist; going back to the first is the honest
              // behaviour.
              onSizeChange(Number(event.target.value));
              onPageChange(1);
            }}
          >
            {SIZE_CHOICES.map((choice) => (
              <option key={choice} value={choice}>
                {choice}
              </option>
            ))}
          </select>
        </label>

        <button
          type="button"
          className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
        >
          Trước
        </button>
        <span>
          Trang {page}/{pages}
        </span>
        <button
          type="button"
          className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
          disabled={page >= pages}
          onClick={() => onPageChange(page + 1)}
        >
          Sau
        </button>
      </div>
    </div>
  );
}
