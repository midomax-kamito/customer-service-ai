/**
 * A form generated from the config payload itself.
 *
 * Nothing about the shape of `AgentConfig` is written down here: the sections,
 * the field names and the value types all come from the draft the server sent.
 * That is deliberate and it is the rule from the project brief — a form with
 * hardcoded field lists would need a frontend deploy every time a section gains
 * a knob, which is exactly the "prompt only changes with a deploy" debt this
 * phase exists to pay off.
 *
 * Validation is the server's job too. A 422 comes back with dotted paths
 * (`rag.kb_top_k`), which is why every input is keyed by its dotted path — the
 * error lands on the field that caused it.
 */

import type { FieldError } from "../../lib/api-client";

type Props = {
  payload: Record<string, unknown>;
  errors: FieldError[];
  onChange: (section: string, field: string, value: unknown) => void;
};

function errorFor(errors: FieldError[], path: string): string | undefined {
  return errors.find((entry) => entry.path === path)?.message;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Objects and arrays are edited as JSON — a price sheet has no simpler shape. */
function JsonField({
  path,
  value,
  error,
  onChange,
}: {
  path: string;
  value: unknown;
  error?: string;
  onChange: (value: unknown) => void;
}) {
  return (
    <label className="block md:col-span-2">
      <span className="mb-1 block text-sm font-medium text-slate-700">{path}</span>
      <textarea
        rows={Math.min(12, JSON.stringify(value, null, 2).split("\n").length)}
        defaultValue={JSON.stringify(value, null, 2)}
        onBlur={(event) => {
          try {
            onChange(JSON.parse(event.target.value));
          } catch {
            // Leave the draft untouched on invalid JSON; the textarea keeps what
            // was typed so nothing is lost while it is being fixed.
          }
        }}
        className={`w-full rounded-md border px-3 py-2 font-mono text-xs ${
          error ? "border-rose-400" : "border-slate-300"
        }`}
      />
      {error && <span className="mt-1 block text-xs text-rose-600">{error}</span>}
    </label>
  );
}

function Field({
  name,
  value,
  error,
  onChange,
}: {
  name: string;
  value: unknown;
  error?: string;
  onChange: (value: unknown) => void;
}) {
  if (typeof value === "boolean") {
    return (
      <label className="flex items-center gap-2 py-2">
        <input type="checkbox" checked={value} onChange={(event) => onChange(event.target.checked)} />
        <span className="text-sm text-slate-700">{name}</span>
      </label>
    );
  }

  if (typeof value === "number") {
    return (
      <label className="block">
        <span className="mb-1 block text-sm font-medium text-slate-700">{name}</span>
        <input
          type="number"
          value={value}
          step="any"
          onChange={(event) => onChange(event.target.value === "" ? 0 : Number(event.target.value))}
          className={`w-full rounded-md border px-3 py-2 text-sm ${
            error ? "border-rose-400" : "border-slate-300"
          }`}
        />
        {error && <span className="mt-1 block text-xs text-rose-600">{error}</span>}
      </label>
    );
  }

  if (typeof value === "string") {
    // Prompts and scripts are long; a single-line input for a system prompt is
    // how a paragraph gets silently truncated by a careless paste.
    const multiline = value.length > 80 || value.includes("\n");
    return (
      <label className={`block ${multiline ? "md:col-span-2" : ""}`}>
        <span className="mb-1 block text-sm font-medium text-slate-700">{name}</span>
        {multiline ? (
          <textarea
            rows={Math.min(16, value.split("\n").length + 2)}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            className={`w-full rounded-md border px-3 py-2 text-sm ${
              error ? "border-rose-400" : "border-slate-300"
            }`}
          />
        ) : (
          <input
            type="text"
            value={value}
            onChange={(event) => onChange(event.target.value)}
            className={`w-full rounded-md border px-3 py-2 text-sm ${
              error ? "border-rose-400" : "border-slate-300"
            }`}
          />
        )}
        {error && <span className="mt-1 block text-xs text-rose-600">{error}</span>}
      </label>
    );
  }

  return <JsonField path={name} value={value} error={error} onChange={onChange} />;
}

export function ConfigForm({ payload, errors, onChange }: Props) {
  return (
    <div className="space-y-5">
      {Object.entries(payload).map(([section, values]) => (
        <section key={section} className="rounded-lg border border-slate-200 bg-white p-4">
          <h3 className="mb-3 font-semibold text-slate-800">{section}</h3>

          {isPlainObject(values) ? (
            <div className="grid gap-4 md:grid-cols-2">
              {Object.entries(values).map(([name, value]) => (
                <Field
                  key={name}
                  name={name}
                  value={value}
                  error={errorFor(errors, `${section}.${name}`)}
                  onChange={(next) => onChange(section, name, next)}
                />
              ))}
            </div>
          ) : (
            <p className="text-sm text-slate-500">Mục này không phải object, sửa ở chế độ JSON.</p>
          )}
        </section>
      ))}
    </div>
  );
}
