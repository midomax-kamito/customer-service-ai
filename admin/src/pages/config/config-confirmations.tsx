/**
 * The two dialogs that stand between an operator and a live change.
 *
 * Both spell out the consequence in numbers rather than asking "bạn có chắc
 * không?" — a dialog with no information in it trains people to click through,
 * which is worse than no dialog at all.
 */

import { ConfirmDialog } from "../../components/confirm-dialog";
import type { DiffResponse } from "../../lib/types";

type Props = {
  confirming: "publish" | "rollback" | null;
  diff: DiffResponse | undefined;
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
  versionNo,
  publishing,
  rollingBack,
  onCancel,
  onPublish,
  onRollback,
}: Props) {
  const risky = diff?.protected_paths ?? [];

  return (
    <>
      <ConfirmDialog
        open={confirming === "publish"}
        title="Publish cấu hình này cho khách thật?"
        // A risky publish gets the destructive styling: changing a bank account
        // number should not look like saving a draft.
        destructive={risky.length > 0}
        busy={publishing}
        detail={
          risky.length > 0 ? (
            <>
              Có <strong>{risky.length}</strong> thay đổi rủi ro cao ({risky.join(", ")}). Khách thật
              sẽ nhận cấu hình mới ngay sau khi publish.
            </>
          ) : (
            <>{diff?.changes.length ?? 0} thay đổi sẽ có hiệu lực với khách thật ngay lập tức.</>
          )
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
