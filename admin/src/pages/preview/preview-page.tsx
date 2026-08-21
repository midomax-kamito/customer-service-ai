/**
 * Edit the draft on the left, talk to it on the right.
 *
 * The chat runs through `/api/internal/chat` with `config_version_id` set to the
 * draft, which means it goes through the production orchestrator, the production
 * tools and the production RAG lookup. There is no preview-only code path, and
 * that is what makes what you see here what a customer will get.
 *
 * The conversation is created by `/api/admin/preview/conversations`, which marks
 * it `is_sandbox` — so nothing said here holds real stock, reaches Haravan, or
 * moves a number on the dashboard (C2).
 */

import { useMutation } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ChatPanel } from "../../components/chat-panel";
import { Badge, Banner, Button, Card } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import type { PreviewConversation } from "../../lib/types";
import { ConfigForm } from "../config/config-form";
import {
  DRAFT,
  useConfigMutations,
  useConfigVersion,
  useConfigVersions,
  useVersionSelection,
} from "../config/use-config-draft";

export function PreviewPage() {
  const versions = useConfigVersions(1, 20);
  const { draft, published, activeId } = useVersionSelection(versions.data?.items);
  const version = useConfigVersion(activeId);
  const { saveDraft, createDraft } = useConfigMutations();

  const [edited, setEdited] = useState<Record<string, unknown> | null>(null);
  const [conversation, setConversation] = useState<PreviewConversation | null>(null);

  const startConversation = useMutation({
    mutationFn: (versionId: number | null) =>
      api.post<PreviewConversation>(
        `/api/admin/preview/conversations${versionId ? `?config_version_id=${versionId}` : ""}`,
      ),
    onSuccess: setConversation,
  });

  // One conversation per visit. Starting a fresh one on every keystroke would
  // lose the thread the operator is testing.
  useEffect(() => {
    if (!conversation && activeId !== null && !startConversation.isPending) {
      startConversation.mutate(activeId);
    }
  }, [activeId, conversation, startConversation]);

  const payload = edited ?? version.data?.payload ?? null;
  const isDraft = version.data?.status === DRAFT;
  const dirty = edited !== null;

  function updateField(section: string, field: string, value: unknown) {
    const base = payload ?? {};
    setEdited({
      ...base,
      [section]: { ...(base[section] as Record<string, unknown>), [field]: value },
    });
  }

  async function saveAndKeepChatting() {
    if (!version.data || !payload) return;
    await saveDraft.mutateAsync({ id: version.data.id, payload });
    setEdited(null);
    // The conversation stays: the next message picks up the saved draft, so the
    // effect of an edit is visible in the SAME thread rather than a new one.
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Xem trước</h1>
        {version.data && <Badge tone={isDraft ? "amber" : "green"}>v{version.data.version_no} · {version.data.status}</Badge>}
        {dirty && <Badge tone="amber">chưa lưu</Badge>}

        <div className="ml-auto flex gap-2">
          {!draft && (
            <Button onClick={() => createDraft.mutate({ fromVersionId: published?.id ?? null })}>
              Tạo draft để thử
            </Button>
          )}
          <Button
            variant="primary"
            onClick={() => void saveAndKeepChatting()}
            disabled={!isDraft || !dirty || saveDraft.isPending}
          >
            {saveDraft.isPending ? "Đang lưu…" : "Lưu draft"}
          </Button>
          <Button onClick={() => setConversation(null)}>Chat mới</Button>
        </div>
      </div>

      <Banner tone="info">
        Khung chat này chạy đúng pipeline production, chỉ khác ở chỗ đọc cấu hình từ draft. Khách
        thật vẫn nhận bản đã publish cho tới khi bấm Publish ở trang Cấu hình.
      </Banner>

      {saveDraft.error && <Banner tone="error">{saveDraft.error.message}</Banner>}

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="max-h-[70vh] space-y-4 overflow-y-auto pr-1">
          {payload ? (
            <ConfigForm payload={payload} errors={[]} onChange={updateField} />
          ) : (
            <Card>
              <p className="text-sm text-slate-500">Đang tải cấu hình…</p>
            </Card>
          )}
        </div>

        <div className="h-[70vh]">
          <ChatPanel
            conversationId={conversation?.conversation_id ?? null}
            configVersionId={activeId}
            disabledReason={conversation ? undefined : "Đang mở hội thoại preview…"}
          />
        </div>
      </div>
    </div>
  );
}
