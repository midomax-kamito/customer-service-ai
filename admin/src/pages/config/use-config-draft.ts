/**
 * All config-engine data access in one hook, shared by Config and Preview.
 *
 * Preview needs the same draft the editor is editing — that is what makes "sửa
 * rồi chat lại thấy hiệu lực ngay" work without publishing. Putting the queries
 * here rather than in the page means both screens hit the same cache entries and
 * one save invalidates both.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, query } from "../../lib/api-client";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import type { ConfigVersionDetail, DiffResponse, Page, ConfigVersionSummary } from "../../lib/types";

export const DRAFT = "draft";
export const PUBLISHED = "published";

export function useConfigVersions(page: number, size: number) {
  return useQuery({
    queryKey: queryKeys.configVersions(page, size),
    queryFn: () =>
      api.get<Page<ConfigVersionSummary>>(
        `/api/admin/config/versions${query({ page, size, sort: "-version_no" })}`,
      ),
  });
}

export function useConfigVersion(versionId: number | null) {
  return useQuery({
    queryKey: queryKeys.configVersion(versionId),
    queryFn: () => api.get<ConfigVersionDetail>(`/api/admin/config/versions/${versionId}`),
    enabled: versionId !== null,
  });
}

export function useConfigDiff(fromId: number | null, toId: number | null) {
  return useQuery({
    queryKey: queryKeys.configDiff(fromId, toId),
    queryFn: () =>
      api.get<DiffResponse>(
        `/api/admin/config/diff${query({ from_version_id: fromId, to_version_id: toId })}`,
      ),
    enabled: fromId !== null && toId !== null && fromId !== toId,
  });
}

/**
 * Pick the version the editor should be working on.
 *
 * An existing draft wins. Otherwise the screen offers to branch one from the
 * published version — never silently, because creating a draft is a change to
 * shared state and two people each getting "their own" draft is how edits get
 * lost.
 */
export function useVersionSelection(versions: ConfigVersionSummary[] | undefined) {
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const draft = versions?.find((version) => version.status === DRAFT) ?? null;
  const published = versions?.find((version) => version.status === PUBLISHED) ?? null;
  const activeId = selectedId ?? draft?.id ?? published?.id ?? null;

  return { draft, published, activeId, setSelectedId };
}

export function useConfigMutations() {
  const queryClient = useQueryClient();
  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.config });
  };

  const saveDraft = useMutation({
    mutationFn: (input: { id: number; payload: Record<string, unknown>; note?: string }) =>
      api.put<ConfigVersionDetail>(`/api/admin/config/versions/${input.id}`, {
        payload: input.payload,
        note: input.note ?? null,
      }),
    onSuccess: invalidate,
  });

  const createDraft = useMutation({
    mutationFn: (input: { fromVersionId: number | null; name?: string }) =>
      api.post<ConfigVersionDetail>("/api/admin/config/versions", {
        from_version_id: input.fromVersionId,
        name: input.name ?? null,
      }),
    onSuccess: invalidate,
  });

  const publish = useMutation({
    mutationFn: (versionId: number) =>
      api.post<ConfigVersionDetail>(`/api/admin/config/versions/${versionId}/publish`),
    onSuccess: invalidate,
  });

  const rollback = useMutation({
    mutationFn: (versionId: number) =>
      api.post<ConfigVersionDetail>(`/api/admin/config/versions/${versionId}/rollback`),
    onSuccess: invalidate,
  });

  return { saveDraft, createDraft, publish, rollback };
}
