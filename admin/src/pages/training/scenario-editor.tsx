/**
 * Write or edit one scenario.
 *
 * The persona field is a prompt for the model that plays the CUSTOMER, which is
 * the thing people get wrong first — so the placeholder shows a persona written
 * in the second person, and the help text says what it is for.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { DetailDrawer } from "../../components/detail-drawer";
import { Banner, Button } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { queryScopes } from "../../lib/query-keys";
import type { AssertionTypeInfo, Scenario, ScenarioUpsert } from "../../lib/types";
import { AssertionEditor } from "./assertion-editor";

const FIELD = "w-full rounded-md border border-slate-300 px-3 py-2 text-sm";

const EMPTY: ScenarioUpsert = {
  name: "",
  description: "",
  persona_prompt: "",
  goal: "",
  max_turns: 8,
  assertions: [],
  is_active: true,
};

type Props = {
  scenario: Scenario | null;
  types: AssertionTypeInfo[];
  onClose: () => void;
};

export function ScenarioEditor({ scenario, types, onClose }: Props) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<ScenarioUpsert>(
    scenario ? { ...scenario } : { ...EMPTY },
  );

  const save = useMutation({
    mutationFn: () =>
      scenario
        ? api.put<Scenario>(`/api/admin/training/scenarios/${scenario.id}`, draft)
        : api.post<Scenario>("/api/admin/training/scenarios", draft),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryScopes.training });
      onClose();
    },
  });

  const set = <K extends keyof ScenarioUpsert>(key: K, value: ScenarioUpsert[K]) =>
    setDraft((current) => ({ ...current, [key]: value }));

  return (
    <DetailDrawer
      open
      title={scenario ? `Sửa “${scenario.name}”` : "Kịch bản mới"}
      subtitle="Khách giả lập do model rẻ đóng vai; bot trả lời bằng đúng pipeline thật."
      actions={
        <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate()}>
          Lưu
        </Button>
      }
      onClose={onClose}
    >
      <div className="space-y-4 px-5 py-4">
        {save.error && <Banner tone="error">{save.error.message}</Banner>}

        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700">Tên kịch bản</span>
          <input
            value={draft.name}
            onChange={(event) => set("name", event.target.value)}
            className={FIELD}
          />
        </label>

        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700">Mô tả</span>
          <input
            value={draft.description}
            onChange={(event) => set("description", event.target.value)}
            placeholder="Kịch bản này bắt lỗi gì?"
            className={FIELD}
          />
        </label>

        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700">
            Vai khách (prompt cho model đóng vai khách)
          </span>
          <textarea
            rows={4}
            value={draft.persona_prompt}
            onChange={(event) => set("persona_prompt", event.target.value)}
            placeholder="Bạn là khách đang tìm giày chạy bộ, ngân sách 2 triệu, hay hỏi kỹ về size."
            className={`${FIELD} font-mono text-xs`}
          />
          <span className="mt-1 block text-xs text-slate-500">
            Viết ở ngôi “bạn”. Đây là lời dặn cho khách giả lập, không phải cho bot bán hàng.
          </span>
        </label>

        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700">Mục tiêu của khách</span>
          <input
            value={draft.goal}
            onChange={(event) => set("goal", event.target.value)}
            placeholder="Đặt được một đơn và nhận mã QR."
            className={FIELD}
          />
        </label>

        <label className="block max-w-48">
          <span className="mb-1 block text-sm font-medium text-slate-700">Số lượt tối đa</span>
          <input
            type="number"
            min={1}
            value={draft.max_turns}
            onChange={(event) => set("max_turns", Number(event.target.value))}
            className={FIELD}
          />
          <span className="mt-1 block text-xs text-slate-500">
            Mỗi lượt là hai lần gọi model. Server vẫn cắt theo trần trong cấu hình.
          </span>
        </label>

        <div>
          <div className="mb-2 text-sm font-medium text-slate-700">Assertion</div>
          <AssertionEditor
            value={draft.assertions}
            types={types}
            onChange={(next) => set("assertions", next)}
          />
        </div>

        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={draft.is_active}
            onChange={(event) => set("is_active", event.target.checked)}
          />
          Đưa vào bộ chạy mặc định
        </label>
      </div>
    </DetailDrawer>
  );
}
