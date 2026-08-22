/**
 * The assertion list inside the scenario form.
 *
 * The types and the parameter each one needs come from `/assertion-types`, not
 * from a list in this file. That is what keeps the dropdown honest: an assertion
 * added on the server appears here on the next page load, and one removed stops
 * being offerable without anybody remembering to edit the frontend.
 *
 * The server validates the same rules again on save — this is a convenience, not
 * the control.
 */

import type { AssertionParamKind, AssertionSpec, AssertionTypeInfo } from "../../lib/types";
import { Button } from "../../components/ui-primitives";

type Props = {
  value: AssertionSpec[];
  types: AssertionTypeInfo[];
  onChange: (next: AssertionSpec[]) => void;
};

const INPUT = "rounded-md border border-slate-300 px-2 py-1 text-sm";

function paramKind(types: AssertionTypeInfo[], type: string): AssertionParamKind {
  return types.find((item) => item.type === type)?.param ?? "none";
}

/** A fresh spec carries only the field its type actually uses. */
function blankFor(type: string, kind: AssertionParamKind): AssertionSpec {
  if (kind === "name") return { type, name: "" };
  if (kind === "text") return { type, text: "" };
  if (kind === "int") return { type, value: 4 };
  if (kind === "bool") return { type, value: true };
  return { type };
}

export function AssertionEditor({ value, types, onChange }: Props) {
  const replace = (index: number, spec: AssertionSpec) =>
    onChange(value.map((item, position) => (position === index ? spec : item)));

  return (
    <div className="space-y-2">
      {value.length === 0 && (
        <p className="text-sm text-slate-500">
          Chưa có assertion nào. Kịch bản không có assertion sẽ luôn báo “passed” — tức là không
          kiểm tra gì cả.
        </p>
      )}

      {value.map((spec, index) => {
        const kind = paramKind(types, spec.type);
        return (
          <div key={index} className="flex flex-wrap items-center gap-2">
            <select
              value={spec.type}
              onChange={(event) => replace(index, blankFor(event.target.value, paramKind(types, event.target.value)))}
              className={INPUT}
            >
              {types.map((item) => (
                <option key={item.type} value={item.type}>
                  {item.type}
                </option>
              ))}
            </select>

            {kind === "name" && (
              <input
                value={spec.name ?? ""}
                placeholder="tên công cụ, vd create_order"
                onChange={(event) => replace(index, { ...spec, name: event.target.value })}
                className={`${INPUT} min-w-56`}
              />
            )}
            {kind === "text" && (
              <input
                value={spec.text ?? ""}
                placeholder="chuỗi cần tìm trong câu trả lời"
                onChange={(event) => replace(index, { ...spec, text: event.target.value })}
                className={`${INPUT} min-w-64`}
              />
            )}
            {kind === "int" && (
              <input
                type="number"
                value={Number(spec.value ?? 0)}
                onChange={(event) =>
                  replace(index, { ...spec, value: Number(event.target.value) })
                }
                className={`${INPUT} w-32`}
              />
            )}
            {kind === "bool" && (
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={spec.value !== false}
                  onChange={(event) => replace(index, { ...spec, value: event.target.checked })}
                />
                phải xảy ra
              </label>
            )}

            <Button
              variant="danger"
              onClick={() => onChange(value.filter((_item, position) => position !== index))}
            >
              Bỏ
            </Button>
          </div>
        );
      })}

      <Button
        onClick={() => {
          const first = types[0];
          if (first) onChange([...value, blankFor(first.type, first.param)]);
        }}
      >
        Thêm assertion
      </Button>
    </div>
  );
}
