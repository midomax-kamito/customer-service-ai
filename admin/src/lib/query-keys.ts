/**
 * One place for every React Query cache key.
 *
 * Keys are centralised because invalidation is the whole reason this app uses a
 * query cache: publishing a config must refresh the version list, the active
 * config AND the diff; re-embedding must refresh the document list. Scattered
 * string arrays are how one of those gets forgotten and the screen shows a value
 * that is no longer live — exactly the failure the config engine exists to
 * prevent.
 */

export const queryKeys = {
  me: ["me"] as const,

  configActive: ["config", "active"] as const,
  configVersions: (page: number, size: number) => ["config", "versions", page, size] as const,
  configVersion: (id: number | null) => ["config", "version", id] as const,
  configDiff: (from: number | null, to: number | null) => ["config", "diff", from, to] as const,

  dashboardUsage: (from: string, to: string, groupBy: string) =>
    ["dashboard", "usage", from, to, groupBy] as const,
  dashboardSummary: (from: string, to: string) => ["dashboard", "summary", from, to] as const,

  kbDocuments: (page: number, size: number, q: string, sort: string) =>
    ["kb", "documents", page, size, q, sort] as const,
  kbDocument: (id: number | null) => ["kb", "document", id] as const,
  kbEstimate: ["kb", "estimate"] as const,
} as const;

/** Prefixes used with `invalidateQueries` after a mutation. */
export const queryScopes = {
  config: ["config"] as const,
  dashboard: ["dashboard"] as const,
  kb: ["kb"] as const,
} as const;
