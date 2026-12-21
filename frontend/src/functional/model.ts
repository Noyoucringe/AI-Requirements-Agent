import type { AccessMe } from "../access/model";

export type StepDef = { step_id: string; title: string; actor: string };
export type Scenario = { scenario_id: string; title: string; description: string; unavailable: string };
export type Blocked = { reason: string; message: string; question: string; unsupported: string[] };
export type Plan = {
  plan_id: string;
  project_name: string | null;
  environment: { environment_id: string; title: string };
  instruction: string;
  status: "ready" | "blocked" | "used" | "expired";
  blocked: Blocked | null;
  scenario: { title: string; expected_behaviour: string; steps: StepDef[] } | null;
  criteria: { criterion_id: string; text: string; requested: boolean }[];
  reference_criteria: { requirement_id: string; version: number; title: string; ref: string; text: string }[];
  explanation: string;
  limits: { run_timeout_seconds: number; environment: string };
  planner: { model: string | null; requests: number; retries: number; tokens: number | null; cost_usd: number | null };
};
export type Review = { decision: "accepted" | "needs_attention"; comment: string; name: string; at: string };
export type Verdict = { criterion_id: string; text: string; verdict: "passed" | "failed" | "not_verified" };
export type Run = {
  run_id: string;
  project_id: string | null;
  scenario: string;
  title: string;
  instruction: string;
  status: string;
  summary: string;
  requested_by: { name: string };
  requested_at: string;
  planned_steps: StepDef[];
  steps: {
    seq: number;
    step_id: string;
    status: string;
    observations?: string[];
    screenshots?: string[];
    error?: string;
    duration_ms?: number;
  }[];
  checks: { check: string; passed: boolean; detail: string }[];
  criteria: Verdict[];
  evidence: { name: string; bytes: number }[];
  evidence_removed_at?: string;
  mode?: string;
  mode_note?: string;
  reviews: Review[];
  can_stop: boolean;
  can_review: boolean;
  stop_requested_by: { name: string } | null;
};
export type HistoryEntry = {
  kind: "run" | "plan";
  id: string;
  project_id: string | null;
  project_name: string | null;
  title: string;
  instruction: string;
  status: string;
  summary: string;
  requested_by: string;
  requested_at: string;
  review: Review | null;
  blocked: Blocked | null;
};
export type Spend = { allowance_usd: number | null; spent_usd: number };
export type Config = {
  environments: { environment_id: string; title: string; description: string; unavailable: string }[];
  spending: { planning: Spend; application: Spend };
  modes?: { mode: string; title: string; description: string; unavailable: string }[];
};
export type LiveAction = {
  actor: string;
  action: string;
  element: string;
  path?: string;
  box?: [number, number, number, number] | null;
  cursor?: [number, number] | null;
  characters?: number;
  status?: string;
  at: string;
};
export type Live = {
  active: boolean;
  status: string;
  mode: string;
  mode_note: string;
  frame: number;
  actor: string;
  actors: string[];
  path: string;
  viewport: { width: number; height: number } | null;
  action: LiveAction | null;
  step: { seq: number; title: string; status: string; actor: string } | null;
  events: (LiveAction & { seq: number })[];
  error: string;
};
export type Diagnostic = {
  seq: number;
  kind: "network" | "console" | "exception" | "dom";
  actor: string;
  step_id: string | null;
  at: string;
  class: "ok" | "expected" | "unexpected" | "warning";
  why: string;
  slow: boolean;
  method?: string;
  path?: string;
  status?: number;
  duration_ms?: number;
  detail?: string;
  error?: string;
  level?: string;
  message?: string;
  headings?: string[];
  dialogs?: string[];
  messages?: string[];
  buttons?: { name: string; disabled: boolean }[];
  fields?: { label: string; type: string; filled: boolean; invalid: boolean }[];
  rows?: number;
};
export type Analysis = {
  hypotheses: { cause: string; evidence: string[]; confidence: "low" | "medium" | "high"; next_check: string }[];
  dropped: number;
  unavailable: string;
  model: string | null;
};
export type Diagnostics = {
  network: Diagnostic[];
  console: Diagnostic[];
  elements: Diagnostic[];
  findings: { cause: string; evidence: string[]; step_id: string | null }[];
  analysis: Analysis | null;
  can_analyze: boolean;
};
export type Counts = Record<string, number>;
export type Report = {
  totals: Counts;
  pass_rate: number | null;
  projects: { project_id: string | null; project_name: string | null; counts: Counts; pass_rate: number | null }[];
  results: {
    run_id: string;
    project_name: string | null;
    title: string;
    status: string;
    summary: string;
    requested_at: string;
    criteria: Verdict[];
    review: Review | null;
  }[];
};

export type SessionBrief = {
  strategy?: "autonomous" | "regression" | "replay" | "smoke";
  device?: string;
  environment?: { environment_id?: string; name?: string } | null;
  session_id: string;
  status: string;
  summary: string;
  requested_by: string;
  requested_at: string;
  finished_at: string | null;
};
export type SessionScenario = {
  scenario_id: string;
  title: string;
  status: string;
  run_id: string | null;
  summary: string;
  steps_total: number;
  steps_passed: number;
  steps_finished: number;
  current_step: { title: string; actor: string } | null;
};
export type Bug = {
  bug_id: string;
  severity: "critical" | "high" | "medium" | "low";
  feature: string;
  run_id: string;
  step: string;
  title: string;
  expected: string;
  actual: string;
  errors: string[];
  cause: string;
  model_causes: string[];
  recommendation: string;
  reproduce: string[];
  screenshots: string[];
};
export type Exploration = {
  device?: string;
  page: string;
  run_id: string;
  version: string;
  reason: string;
  remaining: { actions: number; requests: number; tokens: number; seconds: number; usd: number };
  elapsed: number;
  /** Present on a smoke-suite run: which approved suite was run, and the controls found by a close match for this run only. */
  smoke?: { suite_id: string; name: string; cases: number };
  healed?: { step: string; used: string }[];
  counts: Record<"passed" | "failed" | "blocked" | "unverified" | "running", number>;
  usage: { attempts: number; total_tokens: number | null; estimated_cost_usd: number | null; token_coverage: string };
  inventory: { page: string; role: string; feature: string; fields: string[]; status: string; reason: string; expectations: string[] }[];
  /** Absent on runs recorded before these were kept. */
  pages?: { page: string; open: number }[];
  errors?: { text: string; test: string; expected: boolean }[];
  history: { step: string; test: string; action: string; tool: string; result?: { actual: string }; reproduction: boolean }[];
  tests: {
    id: string; feature: string; objective: string; status: string; expected: string; actual: string; source: string;
    preconditions: string; decision: string; action: string; screenshots: string[]; assertion: string;
    /** "input" and "navigation" steps are not behaviour checks unless they fail. */
    kind?: "test" | "input" | "navigation";
    case?: string;
    references: { requirement_id: string; ref: string; version: number; text: string }[];
    expectation?: { requirement_id: string; ref: string; version: number; quote: string; result: "met" | "unmet" | "uninformative" };
  }[];
  defects: {
    id: string; rule?: string; feature: string; role: string; status: string; severity: string; description: string;
    preconditions: string; expected: string; actual: string; steps: string[]; screenshots: string[];
    diagnostics: Record<string, string>; cause: string; recommendation: string; lead?: string; reproduction?: { actual: string };
  }[];
};
export type Session = SessionBrief & {
  exploration?: Exploration;
  approvals?: string[];
  stop_requested_by: string | null;
  scenarios: SessionScenario[];
  totals: Record<"passed" | "failed" | "blocked" | "cancelled" | "running" | "pending" | "not_run", number>;
  current_run_id: string | null;
  bugs: Bug[];
  coverage: { feature: string; coverage: "exercised" | "partly_exercised" | "not_exercised" | "no_scenario"; not_checked: string }[];
  never_tested: string[];
  finished: boolean;
};
export type SessionSetup = {
  autonomous?: boolean;
  autonomous_unavailable?: string;
  /** Why a session on an authorized application cannot start for this person now; empty when it can. */
  environment_unavailable?: string;
  cost_limit?: number;
  unavailable: string;
  scenarios: { scenario_id: string; title: string; unavailable: string }[];
  investigate: boolean;
  sessions: SessionBrief[];
};

export const BASE = "/functional-tests";
export const BLOCKED_REASONS: Record<string, string> = {
  unsupported: "Not supported",
  ambiguous: "Ambiguous",
  not_permitted: "Not permitted",
  invalid_instruction: "Invalid instruction",
  no_scenario_available: "No scenario can run",
  invalid_response: "Unusable model answer",
  budget_exhausted: "Planning budget reached",
  planner_unavailable: "Planning model unavailable",
  timed_out: "Planning timed out",
};
export const VERDICT = { passed: ["ok", "Passed"], failed: ["bad", "Failed"], not_verified: ["neu", "Not verified"] } as const;
export const DECISION = { accepted: ["ok", "Accepted"], needs_attention: ["warn", "Needs attention"] } as const;

export const active = (status: string) => status === "queued" || status === "running";
export const tone = (status: string) =>
  status === "passed" ? "ok" : status === "failed" ? "bad" : status === "blocked" ? "warn" : status === "cancelled" ? "neu" : "info";
export const evidenceUrl = (run: string, name: string) => `/api${BASE}/runs/${run}/evidence/${encodeURIComponent(name)}`;
export const reportUrl = (run: string) => `/api${BASE}/runs/${run}/report.pdf`;
export const sessionReportUrl = (session: string) => `/api${BASE}/sessions/${session}/report.pdf`;
export const money = (value: number) => "$" + value.toFixed(value && value < 0.01 ? 4 : 2);
export const percent = (value: number | null) => (value === null ? "–" : `${Math.round(value * 100)}%`);

/** Whether the person holds the permission anywhere. The server checks each scope again. */
export const holds = (me: AccessMe, permission: string) =>
  me.capabilities.organization.includes(permission) || me.capabilities.projects.some((p) => p.permissions.includes(permission));

/** Where the person may run tests: the whole organization, or projects their role covers. */
export function scopes(me: AccessMe) {
  const projects = me.capabilities.projects
    .filter((p) => p.permissions.includes("functional_tests.run"))
    .map((p) => ({ id: p.project_id, name: p.name }));
  return me.capabilities.organization.includes("functional_tests.run")
    ? [{ id: "", name: "Whole organization (no project)" }, ...projects]
    : projects;
}
