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

  conversations: (params: Record<string, unknown>) => ["conversations", "list", params] as const,
  conversation: (id: string | null) => ["conversations", "detail", id] as const,

  orders: (params: Record<string, unknown>) => ["orders", "list", params] as const,
  order: (code: string | null) => ["orders", "detail", code] as const,

  transactions: (params: Record<string, unknown>) => ["payments", "list", params] as const,
  transaction: (id: number | null) => ["payments", "detail", id] as const,

  products: (params: Record<string, unknown>) => ["catalog", "products", params] as const,
  syncLogs: (page: number, size: number) => ["catalog", "sync-logs", page, size] as const,

  channels: (page: number, size: number) => ["channels", "list", page, size] as const,

  users: (params: Record<string, unknown>) => ["users", "list", params] as const,

  scenarios: (params: Record<string, unknown>) => ["training", "scenarios", params] as const,
  assertionTypes: ["training", "assertion-types"] as const,
  scenarioRuns: (params: Record<string, unknown>) => ["training", "runs", params] as const,
  scenarioRun: (id: number | null) => ["training", "run", id] as const,
  fewShots: (params: Record<string, unknown>) => ["training", "few-shots", params] as const,
  publishCheck: (draftId: number | null) => ["training", "publish-check", draftId] as const,
} as const;

/** Prefixes used with `invalidateQueries` after a mutation. */
export const queryScopes = {
  config: ["config"] as const,
  dashboard: ["dashboard"] as const,
  kb: ["kb"] as const,
  conversations: ["conversations"] as const,
  orders: ["orders"] as const,
  payments: ["payments"] as const,
  catalog: ["catalog"] as const,
  channels: ["channels"] as const,
  users: ["users"] as const,
  training: ["training"] as const,
} as const;
