/**
 * Draft → diff → publish → rollback, all from the UI.
 *
 * This screen is the debt this phase was written to pay: before it, changing a
 * prompt or a threshold meant a deploy. The safety rails around that power are
 * the diff (never publish blind), the risky-path warning, and a rollback that is
 * one click and one confirmation away.
 *
 * The server remains the authority on everything: it validates the payload, it
 * decides which paths are protected, and it is what refuses an editor publishing
 * a change to a bank account number (C4). This page only makes those rules
 * visible.
 */

import { useState } from "react";

import { DiffView } from "../../components/diff-view";
import { Badge, Banner, Button, Card } from "../../components/ui-primitives";
import { ApiError } from "../../lib/api-client";
import { ConfigConfirmations } from "./config-confirmations";
import { ConfigForm } from "./config-form";
import {
  DRAFT,
  useConfigDiff,
  useConfigMutations,
  useConfigVersion,
  useConfigVersions,
  useVersionSelection,
} from "./use-config-draft";
import { VersionHistory } from "./version-history";

export function ConfigPage() {
  const [page, setPage] = useState(1);
  const versions = useConfigVersions(page, 20);
  const { draft, published, activeId, setSelectedId } = useVersionSelection(versions.data?.items);

  const version = useConfigVersion(activeId);
  const diff = useConfigDiff(published?.id ?? null, draft?.id ?? null);
  const { saveDraft, createDraft, publish, rollback } = useConfigMutations();

  // Local edits live here until Save; the server payload is the baseline.
  const [edited, setEdited] = useState<Record<string, unknown> | null>(null);
  const [rawMode, setRawMode] = useState(false);
  const [confirming, setConfirming] = useState<"publish" | "rollback" | null>(null);

  const payload = edited ?? version.data?.payload ?? null;
  const isDraft = version.data?.status === DRAFT;
  const dirty = edited !== null;

  const errors = saveDraft.error instanceof ApiError ? saveDraft.error.details : [];
  const failure = [saveDraft.error, publish.error, rollback.error, createDraft.error].find(Boolean);

  function updateField(section: string, field: string, value: unknown) {
    const base = payload ?? {};
    const sectionValues = { ...(base[section] as Record<string, unknown>), [field]: value };
    setEdited({ ...base, [section]: sectionValues });
  }

  async function save() {
    if (!version.data || !payload) return;
    await saveDraft.mutateAsync({ id: version.data.id, payload });
    setEdited(null);
  }

  const riskyCount = diff.data?.protected_paths.length ?? 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Cấu hình agent</h1>
        {version.data && (
          <Badge tone={isDraft ? "amber" : "green"}>
            v{version.data.version_no} · {version.data.status}
          </Badge>
        )}
        {dirty && <Badge tone="amber">có thay đổi chưa lưu</Badge>}

        <div className="ml-auto flex flex-wrap gap-2">
          <Button onClick={() => setRawMode(!rawMode)}>{rawMode ? "Xem form" : "Xem JSON"}</Button>

          {!draft && (
            <Button
              onClick={() => createDraft.mutate({ fromVersionId: published?.id ?? null })}
              disabled={createDraft.isPending}
            >
              Tạo draft từ bản đang chạy
            </Button>
          )}

          <Button variant="primary" onClick={() => void save()} disabled={!isDraft || !dirty || saveDraft.isPending}>
            {saveDraft.isPending ? "Đang lưu…" : "Lưu draft"}
          </Button>

          <Button
            variant="primary"
            onClick={() => setConfirming("publish")}
            disabled={!draft || dirty || publish.isPending}
            title={dirty ? "Lưu draft trước khi publish" : undefined}
          >
            Publish
          </Button>

          <Button
            variant="danger"
            onClick={() => setConfirming("rollback")}
            disabled={!version.data || version.data.status !== "archived"}
            title="Chọn một version cũ trong danh sách rồi rollback về nó"
          >
            Rollback về version này
          </Button>
        </div>
      </div>

      {failure && <Banner tone="error">{failure.message}</Banner>}
      {errors.length > 0 && (
        <Banner tone="error">
          Cấu hình chưa hợp lệ ở {errors.length} chỗ — lỗi hiển thị ngay dưới từng ô.
        </Banner>
      )}
      {!isDraft && version.data && (
        <Banner tone="info">
          Đang xem version đã publish nên chỉ đọc. Tạo draft để chỉnh sửa.
        </Banner>
      )}

      <Card title={`Khác biệt so với bản đang chạy${riskyCount ? ` (${riskyCount} mục rủi ro cao)` : ""}`}>
        {diff.isLoading ? (
          <p className="text-sm text-slate-500">Đang tải…</p>
        ) : diff.data ? (
          <DiffView changes={diff.data.changes} protectedPaths={diff.data.protected_paths} />
        ) : (
          <p className="text-sm text-slate-500">Chưa có draft để so sánh.</p>
        )}
      </Card>

      {payload &&
        (rawMode ? (
          <Card title="JSON thô">
            <textarea
              rows={28}
              defaultValue={JSON.stringify(payload, null, 2)}
              onBlur={(event) => {
                try {
                  setEdited(JSON.parse(event.target.value));
                } catch {
                  /* invalid JSON: keep the last good payload */
                }
              }}
              className="w-full rounded-md border border-slate-300 p-3 font-mono text-xs"
            />
          </Card>
        ) : (
          <ConfigForm payload={payload} errors={errors} onChange={updateField} />
        ))}

      <VersionHistory
        data={versions.data}
        page={page}
        onPageChange={setPage}
        onSelect={(versionId) => {
          setSelectedId(versionId);
          setEdited(null);
        }}
      />

      <ConfigConfirmations
        confirming={confirming}
        diff={diff.data}
        versionNo={version.data?.version_no}
        publishing={publish.isPending}
        rollingBack={rollback.isPending}
        onCancel={() => setConfirming(null)}
        onPublish={async () => {
          if (draft) await publish.mutateAsync(draft.id);
          setConfirming(null);
        }}
        onRollback={async () => {
          if (version.data) await rollback.mutateAsync(version.data.id);
          setConfirming(null);
        }}
      />
    </div>
  );
}
