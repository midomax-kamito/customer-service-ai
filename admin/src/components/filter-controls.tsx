/**
 * The controls that sit above a server-paged table.
 *
 * They set query parameters and nothing else — no component here ever filters
 * rows it was handed. "Tất cả" is the empty string, which `query()` drops from
 * the URL, so the unfiltered case sends no parameter at all.
 */

type Option = { value: string; label: string };

export function FilterSelect({
  label,
  value,
  options,
  onChange,
  allLabel = "Tất cả",
}: {
  label: string;
  value: string;
  options: Option[];
  onChange: (value: string) => void;
  allLabel?: string;
}) {
  return (
    <label className="flex items-center gap-1.5 text-sm text-slate-600">
      <span>{label}</span>
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="rounded-md border border-slate-300 px-2 py-1.5 text-sm"
      >
        <option value="">{allLabel}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}

export function SearchBox({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
}) {
  return (
    <input
      type="search"
      value={value}
      placeholder={placeholder}
      onChange={(event) => onChange(event.target.value)}
      className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
    />
  );
}

export function FilterToggle({
  label,
  checked,
  onChange,
  hint,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  hint?: string;
}) {
  return (
    <label className="flex items-center gap-1.5 text-sm text-slate-600" title={hint}>
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="h-4 w-4 rounded border-slate-300"
      />
      <span>{label}</span>
    </label>
  );
}

export function DateRange({
  from,
  to,
  onFrom,
  onTo,
}: {
  from: string;
  to: string;
  onFrom: (value: string) => void;
  onTo: (value: string) => void;
}) {
  return (
    <div className="flex items-center gap-1.5 text-sm text-slate-600">
      <input
        type="date"
        value={from}
        onChange={(event) => onFrom(event.target.value)}
        className="rounded-md border border-slate-300 px-2 py-1.5 text-sm"
        aria-label="Từ ngày"
      />
      <span>→</span>
      <input
        type="date"
        value={to}
        onChange={(event) => onTo(event.target.value)}
        className="rounded-md border border-slate-300 px-2 py-1.5 text-sm"
        aria-label="Đến ngày"
      />
    </div>
  );
}
