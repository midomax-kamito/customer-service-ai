/**
 * The two dialogs that stand between an operator and a live change.
 *
 * Both spell out the consequence in numbers rather than asking "bạn có chắc
 * không?" — a dialog with no information in it trains people to click through,
 * which is worse than no dialog at all.
 */

import { ConfirmDialog } from "../../components/confirm-dialog";
import type { DiffResponse, PublishCheck } from "../../lib/types";

type Props = {
  confirming: "publish" | "rollback" | null;
  diff: DiffResponse | undefined;
  publishCheck: PublishCheck | undefined;
  acknowledged: boolean;
  onAcknowledge: (value: boolean) => void;
  versionNo: number | undefined;
  publishing: boolean;
  rollingBack: boolean;
  onCancel: () => void;
  onPublish: () => void;
  onRollback: () => void;
};

export function ConfigConfirmations({
  confirming,
  diff,
  publishCheck,
  acknowledged,
  onAcknowledge,
  versionNo,
  publishing,
  rollingBack,
  onCancel,
  onPublish,
  onRollback,
}: Props) {
  const risky = diff?.protected_paths ?? [];
  // A scenario that used to pass and now fails is the one case where reading
  // the dialog is not enough; the tick makes ignoring it a deliberate act.
  const regressions = publishCheck?.regressions ?? [];

  return (
    <>
      <ConfirmDialog
        open={confirming === "publish"}
        title="Publish cấu hình này cho khách thật?"
        // A risky publish gets the destructive styling: changing a bank account
        // number should not look like saving a draft.
        destructive={risky.length > 0 || regressions.length > 0}
        busy={publishing}
        confirmDisabled={regressions.length > 0 && !acknowledged}
        detail={
          <div className="space-y-3">
            {risky.length > 0 ? (
              <p>
                Có <strong>{risky.length}</strong> thay đổi rủi ro cao ({risky.join(", ")}). Khách
                thật sẽ nhận cấu hình mới ngay sau khi publish.
              </p>
            ) : (
              <p>{diff?.changes.length ?? 0} thay đổi sẽ có hiệu lực với khách thật ngay lập tức.</p>
            )}

            {regressions.length > 0 && (
              <div className="rounded-md border border-rose-200 bg-rose-50 p-2 text-rose-900">
                <p>
                  <strong>{regressions.length} kịch bản</strong> đang đạt trên bản chạy thật nhưng
                  trượt trên draft: {regressions.map((row) => row.scenario_name).join(", ")}.
                </p>
                <label className="mt-2 flex items-start gap-2">
                  <input
                    type="checkbox"
                    checked={acknowledged}
                    onChange={(event) => onAcknowledge(event.target.checked)}
                    className="mt-0.5"
                  />
                  <span>Tôi đã đọc và vẫn muốn publish.</span>
                </label>
              </div>
            )}

            {publishCheck && !publishCheck.draft_has_runs && (
              <p className="text-amber-800">
                Draft này chưa chạy kịch bản lần nào, nên không có gì để đối chiếu.
              </p>
            )}
          </div>
        }
        confirmLabel="Publish"
        onCancel={onCancel}
        onConfirm={onPublish}
      />

      <ConfirmDialog
        open={confirming === "rollback"}
        title={`Quay về version ${versionNo}?`}
        destructive
        busy={rollingBack}
        detail="Bot sẽ chạy lại đúng hành vi của version này. Lịch sử version vẫn được giữ nguyên."
        confirmLabel="Rollback"
        onCancel={onCancel}
        onConfirm={onRollback}
      />
    </>
  );
}
