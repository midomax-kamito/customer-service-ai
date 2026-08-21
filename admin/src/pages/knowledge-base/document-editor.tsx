/**
 * Create or edit one knowledge base document.
 *
 * A document that has never been embedded (`chunk_count === 0`) is invisible to
 * the bot, and this panel says so — that gap between "saved" and "the bot knows
 * it" is the single most confusing thing about a knowledge base and it deserves
 * a sentence rather than a support ticket.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { Badge, Banner, Button, Card, TextField } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { queryScopes } from "../../lib/query-keys";
import type { KbDocumentDetail } from "../../lib/types";

type Props = {
  document: KbDocumentDetail | null;
  onClose: () => void;
};

export function DocumentEditor({ document, onClose }: Props) {
  const queryClient = useQueryClient();
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [isActive, setIsActive] = useState(true);

  useEffect(() => {
    setTitle(document?.title ?? "");
    setText(document?.raw_text ?? "");
    setIsActive(document?.is_active ?? true);
  }, [document]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.kb });
  };

  const save = useMutation({
    mutationFn: () => {
      const body = { title, raw_text: text, is_active: isActive };
      return document
        ? api.put<KbDocumentDetail>(`/api/admin/kb/documents/${document.id}`, body)
        : api.post<KbDocumentDetail>("/api/admin/kb/documents", body);
    },
    onSuccess: () => {
      invalidate();
      onClose();
    },
  });

  const reindex = useMutation({
    mutationFn: () => api.post(`/api/admin/kb/reindex?document_id=${document?.id}`),
    onSuccess: invalidate,
  });

  const needsEmbedding = document !== null && document.chunk_count === 0;

  return (
    <Card
      title={document ? `Sửa tài liệu #${document.id}` : "Tài liệu mới"}
      actions={
        <div className="flex gap-2">
          {document && (
            <Button onClick={() => reindex.mutate()} disabled={reindex.isPending}>
              {reindex.isPending ? "Đang xếp hàng…" : "Embed lại tài liệu này"}
            </Button>
          )}
          <Button onClick={onClose}>Đóng</Button>
          <Button variant="primary" onClick={() => save.mutate()} disabled={!title || save.isPending}>
            {save.isPending ? "Đang lưu…" : "Lưu"}
          </Button>
        </div>
      }
    >
      <div className="space-y-3">
        {save.error && <Banner tone="error">{save.error.message}</Banner>}
        {reindex.isSuccess && (
          <Banner tone="info">Đã xếp hàng embed. Số chunk sẽ cập nhật khi worker chạy xong.</Banner>
        )}
        {needsEmbedding && (
          <Banner tone="warning">
            Tài liệu chưa được embed nên bot chưa dùng được. Bấm “Embed lại tài liệu này” sau khi lưu.
          </Banner>
        )}

        <TextField label="Tiêu đề" value={title} onChange={setTitle} />

        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700">Nội dung</span>
          <textarea
            rows={16}
            value={text}
            onChange={(event) => setText(event.target.value)}
            className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
            placeholder="Chính sách đổi trả, bảng size, câu hỏi thường gặp…"
          />
          <span className="mt-1 block text-xs text-slate-500">{text.length} ký tự</span>
        </label>

        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={isActive}
            onChange={(event) => setIsActive(event.target.checked)}
          />
          <span>Đang dùng (bot được phép trích dẫn)</span>
        </label>

        {document && (
          <div className="text-xs text-slate-500">
            <Badge>{document.chunk_count} chunk</Badge> · nguồn {document.source_type}
            {document.file_name ? ` · ${document.file_name}` : ""}
          </div>
        )}
      </div>
    </Card>
  );
}
