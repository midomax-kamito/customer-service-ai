/**
 * Wire shapes for the training screens (Phase 06).
 *
 * `AssertionSpec` mirrors the Pydantic model exactly, including the fact that
 * only ONE of `name` / `text` / `value` is meaningful per type. Which one that
 * is comes from `/assertion-types` at run time rather than being hardcoded here
 * — adding an assertion on the server must not need a frontend deploy.
 */

export type AssertionSpec = {
  type: string;
  name?: string | null;
  text?: string | null;
  value?: number | boolean | null;
};

export type AssertionParamKind = "name" | "text" | "int" | "bool" | "none";

export type AssertionTypeInfo = {
  type: string;
  param: AssertionParamKind;
};

export type Scenario = {
  id: number;
  name: string;
  description: string;
  persona_prompt: string;
  goal: string;
  max_turns: number;
  assertions: AssertionSpec[];
  is_active: boolean;
  updated_at: string;
};

export type ScenarioUpsert = Omit<Scenario, "id" | "updated_at">;

export type RunStatus = "running" | "passed" | "failed" | "error" | "aborted_budget";

export type ScenarioRun = {
  id: number;
  scenario_id: number;
  scenario_name: string;
  config_version_id: number | null;
  batch_id: string | null;
  conversation_id: string | null;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  turns: number;
  tokens_in: number;
  tokens_out: number;
  cost_vnd: number;
  pass_count: number;
  fail_count: number;
  error_message: string | null;
};

export type TranscriptTurn = {
  role: "customer" | "bot";
  text: string;
  tool_calls: { tool: string; args?: unknown }[];
};

export type AssertionResult = {
  type: string;
  passed: boolean;
  detail: string;
  soft: boolean;
};

export type ScenarioRunDetail = ScenarioRun & {
  transcript: TranscriptTurn[];
  assertion_results: AssertionResult[];
};

export type RunAccepted = {
  batch_id: string;
  scenario_count: number;
  budget_tokens: number;
  budget_vnd: number;
};

export type FewShotExample = {
  id: number;
  source_message_id: number | null;
  user_text: string;
  reply_text: string;
  tags: string[];
  is_active: boolean;
  model: string;
  created_at: string;
  updated_at: string;
};

export type ScenarioComparison = {
  scenario_id: number;
  scenario_name: string;
  draft_status: RunStatus | null;
  published_status: RunStatus | null;
  regressed: boolean;
  improved: boolean;
};

export type PublishCheck = {
  draft_version_id: number;
  published_version_id: number | null;
  draft_pass: number;
  draft_fail: number;
  published_pass: number;
  published_fail: number;
  regressions: ScenarioComparison[];
  items: ScenarioComparison[];
  draft_has_runs: boolean;
};
