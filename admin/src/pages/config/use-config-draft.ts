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

/**
 * Is the local draft different from what the server holds?
 *
 * Comparing the two payloads, rather than tracking a boolean, is what keeps the
 * dirty badge honest after a save: the editor sets its local copy to the
 * response, so the two are equal again and nothing has to be reset by hand.
 *
 * Key order is stable — the local copy is built by spreading the server's — so
 * a stringify comparison is enough for an object this size.
 */
export function isDirty(
  edited: Record<string, unknown> | null,
  saved: Record<string, unknown> | null | undefined,
): boolean {
  if (edited === null) return false;
  return JSON.stringify(edited) !== JSON.stringify(saved ?? null);
}


/**
 * Local editing state for one config version.
 *
 * The baseline lives HERE, in component state, rather than being read back out
 * of the query cache. An editor must not depend on cache freshness to know
 * whether it has unsaved work: a refetch that resolves late (or not at all)
 * would otherwise leave "chưa lưu" showing over a saved draft, or — worse —
 * put pre-save values back on screen and make an operator edit twice.
 *
 * Measured in the browser on 2026-08-21: after saving a model change, the
 * cached copy still held the old payload, so both the form and the badge lied.
 *
 * `adopt` is called with whatever the server last confirmed: the version that
 * loaded, or the response to a save.
 */
export function useDraftEditor(version: ConfigVersionDetail | undefined) {
  const [baseline, setBaseline] = useState<Record<string, unknown> | null>(null);
  const [edited, setEdited] = useState<Record<string, unknown> | null>(null);
  const [loadedId, setLoadedId] = useState<number | null>(null);

  // Adopt a version when the selection changes. Deliberately keyed on the id
  // alone: a refetch of the SAME version must never overwrite work in progress.
  if (version && version.id !== loadedId) {
    setLoadedId(version.id);
    setBaseline(version.payload);
    setEdited(version.payload);
  }

  const payload = edited ?? version?.payload ?? null;

  function updateField(section: string, field: string, value: unknown) {
    const base = payload ?? {};
    setEdited({
      ...base,
      [section]: { ...(base[section] as Record<string, unknown>), [field]: value },
    });
  }

  function replacePayload(next: Record<string, unknown>) {
    setEdited(next);
  }

  /** Call with the payload the server confirmed it stored. */
  function adopt(saved: Record<string, unknown>) {
    setBaseline(saved);
    setEdited(saved);
  }

  return { payload, dirty: isDirty(edited, baseline), updateField, replacePayload, adopt };
}


export function useConfigMutations() {
  const queryClient = useQueryClient();

  /**
   * Seed the cache from the mutation's own response, THEN invalidate.
   *
   * Invalidation alone is a race: the refetch is still in flight when the
   * component re-renders, so the editor briefly shows the payload as it was
   * BEFORE the save. On a config editor that is worse than cosmetic — an
   * operator reads their change as lost and edits again. The server already
   * returned the saved version, so there is nothing to wait for.
   *
   * Observed in the browser on 2026-08-21: saving a draft that switched
   * `llm.model` left the old model in the form while the draft on the server
   * (and the next preview turn) already used the new one.
   */
  const settle = (version: ConfigVersionDetail) => {
    queryClient.setQueryData(queryKeys.configVersion(version.id), version);
    void queryClient.invalidateQueries({ queryKey: queryScopes.config });
  };

  const saveDraft = useMutation({
    mutationFn: (input: { id: number; payload: Record<string, unknown>; note?: string }) =>
      api.put<ConfigVersionDetail>(`/api/admin/config/versions/${input.id}`, {
        payload: input.payload,
        note: input.note ?? null,
      }),
    onSuccess: settle,
  });

  const createDraft = useMutation({
    mutationFn: (input: { fromVersionId: number | null; name?: string }) =>
      api.post<ConfigVersionDetail>("/api/admin/config/versions", {
        from_version_id: input.fromVersionId,
        name: input.name ?? null,
      }),
    onSuccess: settle,
  });

  const publish = useMutation({
    mutationFn: (versionId: number) =>
      api.post<ConfigVersionDetail>(`/api/admin/config/versions/${versionId}/publish`),
    onSuccess: settle,
  });

  const rollback = useMutation({
    mutationFn: (versionId: number) =>
      api.post<ConfigVersionDetail>(`/api/admin/config/versions/${versionId}/rollback`),
    onSuccess: settle,
  });

  return { saveDraft, createDraft, publish, rollback };
}
