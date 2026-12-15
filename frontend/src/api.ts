export type Kind = "Text" | "Voice" | "Audio" | "Word" | "Excel" | "Video";
export type Page =
  | "control"
  | "projects"
  | "generate"
  | "review"
  | "approved"
  | "rejected"
  | "history"
  | "settings"
  | "org"
  | "users"
  | "integrations"
  | "governance"
  | "security"
  | "account"
  | "help";
/** Sign-in providers this build knows about. "password" is the local account itself. */
export type ProviderKey = "google.com" | "microsoft.com";
export type Account = {
  email: string;
  name: string;
  /** Stable identifier. Roles are no longer part of the account: access comes from memberships. */
  account_id?: string;
  /** Providers linked to this account, by identifier. Details live on the Account page. */
  providers?: string[];
  last_login_provider?: string | null;
  /** False for a Google-only account, which is never asked to confirm a password. */
  has_password?: boolean;
};
/** Which federated providers the server can actually verify right now. */
export type FederatedStatus = {
  enabled: boolean;
  /** True when a verified, unknown Google identity may create its own account. */
  registration?: boolean;
  providers: Record<
    string,
    { available: boolean; configured: boolean; implemented: boolean; label: string }
  >;
};
export type ConnectedProvider = {
  provider: ProviderKey;
  key: string | null;
  label: string;
  linked: boolean;
  email: string | null;
  linked_at: string | null;
  available: boolean;
  configured: boolean;
  implemented: boolean;
  unsupported_reason: string | null;
};
export type Connected = {
  password: { linked: boolean; label: string };
  providers: ConnectedProvider[];
  last_login_provider: string | null;
  last_login_at: string | null;
};
export type Workspace = {
  organization_id: string;
  name: string;
  description: string;
  status: string;
};

export type AuthState = {
  authenticated: boolean;
  enforced: boolean;
  configured?: boolean;
  account?: Account | null;
  csrf?: string | null;
  federated?: FederatedStatus;
  provider?: string;
};
export type CatalogEntry = {
  name: string;
  description: string;
  project_id: string;
  feature_id?: string;
  release_id?: string;
  updated_at?: string;
  created_at?: string;
  counts?: Record<string, number>;
  /** Figures the caller may not see ("requirements", "analyses"): they are absent, not zero. */
  restricted_counts?: string[];
};
export type AccessSummary = {
  pending_access: boolean;
  migration_required: boolean;
  memberships: unknown[];
};
export type ProviderSummary = {
  provider: string;
  label: string;
  base_url: string;
  local: boolean;
  configured: boolean;
  model: string;
  output_mode: string;
  discovery: boolean;
};
export type ModelList = {
  provider: string;
  models: string[];
  reachable: boolean;
  source: "discovery" | "manual";
  detail: string;
};
export type ConnectionResult = {
  status: string;
  provider: string;
  model: string;
  local: boolean;
  connectivity: string;
  structured_output: string;
  detail: string;
};
export type Prefs = {
  model: string;
  provider: string;
  provider_label: string;
  base_url: string;
  output_mode: string;
  models: Record<string, string>;
  providers: ProviderSummary[];
  configured: boolean;
  local: boolean;
  beam_size: number;
  vad_filter: boolean;
  speech_model: string;
  device: string;
  compute: string;
  max_files: number;
  max_file_mb: number;
  max_total_mb: number;
};
export type Source = {
  source_id: string;
  source_type: string;
  filename: string;
  size: number;
  status: string;
};
/** A source of an analysis with the extracted text segments the model was given. */
export type SourceInput = Source & {
  segments: { segment_id: string; source_id: string; text: string; reference: Record<string, unknown> }[];
};
export type QualityEvaluation = {
  readiness?: string;
  strengths?: string[];
  gaps?: string[];
  missing_scenarios?: string[];
  stakeholder_questions?: string[];
  assumptions?: string[];
  improved_user_story?: string;
  improved_acceptance_criteria?: string[];
  evaluation_status: string;
  last_failure?: string | null;
  quality_score: number | null;
  classification: string | null;
  original_total: number | null;
  components: Record<string, { points: number; maximum: number; reason: string }>;
  score_caps: { limit: number; reason: string }[];
  explanation: string;
  missing_information: string[];
  ambiguities: string[];
  testability_findings: string[];
  recommendations: string[];
  rubric_version: string;
  template_version: string | null;
  content_version: number;
  evaluator_model: string | null;
  evaluator_provider: string | null;
  evaluated_at: string | null;
};
export type Evaluation = {
  retrieved_references?: { segment_id: string; filename: string; reference: Record<string, unknown> }[];
  claim_findings?: {field: string; status: string; finding: string}[];
  /** Set when a later re-check failed and this earlier result for the same version was kept. */
  last_failure?: string | null;
  evaluation_status: "evaluated" | "failed" | "unavailable" | "required";
  alignment_score: number | null;
  alignment_band: string | null;
  alignment_reason: string;
  components: Record<string, number> | null;
  assumptions: string[];
  unsupported_claims: string[];
  clarification_questions: string[];
  score_caps: string[];
  evaluated_at: string | null;
  evaluator_model: string | null;
  evaluation_version: number;
  content_version: number;
  error: string | null;
};
export type UsageTotals = {
  provider: string | null;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  requests: number;
  retries: number;
  inference_seconds: number;
  analysis_seconds?: number;
  tokens_available: boolean;
  stages?: Record<string, number>;
  operations?: number;
  attempts?: number;
  token_coverage?: "complete" | "partial" | "unavailable";
  token_fields?: Record<string, "complete" | "partial" | "unavailable">;
  failures?: Record<string, number>;
  /** Part of output_tokens and input_tokens respectively; absent when not reported. */
  reasoning_tokens?: number | null;
  cached_input_tokens?: number | null;
  estimated_cost_usd?: number | null;
  price_as_of?: string | null;
  budget_exhausted?: string | null;
  retrieval?: {
    mode: "hybrid" | "keyword_only";
    chunks: number;
    embeddings: number;
    passages: number;
    context_characters: number;
    latency_ms: number;
    indexing_ms: number;
  } | null;
};
/** What an analysis cost and what context it used, saying so where a figure was not reported. */
export function costAndContext(u: UsageTotals) {
  const r = u.retrieval;
  const count = (n: number) => n.toLocaleString();
  return [
    u.estimated_cost_usd == null ? "cost unavailable" : "about $" + u.estimated_cost_usd.toFixed(4),
    u.reasoning_tokens == null ? "reasoning tokens not reported" : count(u.reasoning_tokens) + " reasoning",
    u.cached_input_tokens == null ? "cached input not reported" : count(u.cached_input_tokens) + " cached input",
    (u.attempts ?? u.requests) + " HTTP attempts",
    r
      ? `${r.embeddings} embeddings · ${r.passages} passages (${count(r.context_characters)} characters) in ${r.latency_ms} ms` +
        (r.mode === "keyword_only" ? " · keyword retrieval only" : "")
      : "no retrieval",
    u.budget_exhausted ?? "",
  ]
    .filter(Boolean)
    .join(" · ");
}
export type Session = {
  session_id: string;
  usage?: UsageTotals;
  evaluated_count?: number;
  unevaluated_count?: number;
  project_id?:string; feature_id?:string; release_id?:string;
  session_title?: string;
  created_at: string;
  updated_at?: string;
  status: string;
  stage: string;
  evaluation_error?: string | null;
  provider?: string;
  model?: string;
  configuration?: { provider?: string; model?: string; local?: boolean };
  summary: string;
  count: number;
  source_count: number;
  error?: string;
  sources?: Source[];
};
export type Criterion = {
  description: string;
  origin: "explicit" | "suggested";
};
/** Where a template field's value came from. "tbd" and "not_applicable" carry an empty value. */
export type FieldState = "stated" | "inferred" | "suggested" | "tbd" | "not_applicable";
/** One template field together with its provenance. `note` holds a TBD question or N/A reason. */
export type Entry = { value: string; state: FieldState; note: string };
export type Priority = "Must Have" | "Should Have" | "Could Have" | "Won't Have" | "TBD";
export type Provenance = "source_stated" | "inferred" | "suggested";
export type TemplateMetadata = {
  product: Entry;
  module: Entry;
  requirement_type: Entry;
  priority: Priority;
  priority_note: string;
  business_owner: Entry;
  business_analyst: Entry;
  author: Entry;
  source_reference: Entry;
  dependencies: string[];
};
export type BusinessContext = {
  background: Entry;
  objective: Entry;
  in_scope: string[];
  out_of_scope: string[];
  personas: string[];
  assumptions: string[];
  constraints: string[];
};
export type UserStory = {
  as_a: Entry;
  i_want_to: Entry;
  so_that: Entry;
  trigger: Entry;
  preconditions: string[];
  postconditions: string[];
};
export type FunctionalRequirement = {
  ref: string;
  behaviour: string;
  priority: Priority;
  notes: string;
  sources: string[];
};
export type WorkflowStep = {
  step: number;
  actor_action: string;
  system_response: string;
  next_step: string;
};
export type AcceptanceCriterion = {
  ref: string;
  title: string;
  given: string;
  when: string;
  then: string;
  sources: string[];
  provenance: Provenance;
  clarification: string;
};
export type TemplateClarifications = {
  notes: string[];
  missing_information: string[];
  ambiguities: string[];
  unsupported_claims: string[];
  questions: string[];
  assumption_status: "unvalidated" | "validated" | "rejected";
  owner: Entry;
};
/** The canonical requirement template. Legacy records carry null and read as unrecorded. */
export type Template = {
  template_version: string;
  metadata: TemplateMetadata;
  business: BusinessContext;
  story: UserStory;
  functional: FunctionalRequirement[];
  workflow: WorkflowStep[];
  criteria: AcceptanceCriterion[];
  clarifications: TemplateClarifications;
};
/** Template 2.0 sections (6 to 12 of the standard template). Authored by people, never by a model. */
export type Rule = { ref: string; rule: string; behaviour: string; owner: string };
export type ExceptionScenario = { scenario: string; condition: string; response: string; criterion_ref: string };
export type NonFunctional = {
  category: string;
  target: string;
  measurement: string;
  applicable: "yes" | "no" | "tbd";
  rationale: string;
};
export type DataIntegration = {
  data_fields: Entry;
  data_source: Entry;
  integration: Entry;
  roles_permissions: Entry;
  sensitive_data: Entry;
  audit_trail: Entry;
};
export type OpenItem = {
  type: "dependency" | "risk" | "open_question";
  description: string;
  owner: string;
  status: string;
  due: string;
};
export type QATestability = {
  test_data: Entry;
  test_environment: Entry;
  automation: Entry;
  definition_of_done: Entry;
  test_types: string[];
};
export type SignOff = {
  role: string;
  name: string;
  decision: "pending" | "approved" | "changes_requested" | "rejected";
  comments: string;
  date: string;
};
export type Sections = {
  sections_version: string;
  rules: Rule[];
  exceptions: ExceptionScenario[];
  nfrs: NonFunctional[];
  data: DataIntegration;
  open_items: OpenItem[];
  qa: QATestability;
  sign_offs: SignOff[];
};
export type ChecklistItem = { key: string; text: string; state: "met" | "not_met" | "unknown"; basis: string };
export type Checklist = { available: boolean; reason: string; items: ChecklistItem[] };
export type Content = {
  title: string;
  description: string;
  acceptance_criteria: Criterion[];
  clarification_notes: string[];
  template?: Template | null;
  /** Present only on a requirement upgraded to template 2.0; absent means version 1.0. */
  sections?: Sections | null;
};
/** The standard rendering of a structured user story, or "" when nothing is known. */
export const storySentence = (story: UserStory) => {
  const part = (e: Entry) => e.value || "TBD";
  if (!story.as_a.value && !story.i_want_to.value && !story.so_that.value) return "";
  return `As a ${part(story.as_a)}, I want to ${part(story.i_want_to)}, so that ${part(story.so_that)}.`;
};
/** How a field should read in the interface: its value, or why there is none. */
export const entryLabel = (e: Entry) =>
  e.value ? e.value : e.state === "not_applicable" ? "N/A" : "TBD";
export type RecordItem = Content & {
  session_number: number;
  sequence: number;
  requirement_id: string;
  session_id: string;
  project_id?:string; feature_id?:string; release_id?:string;
  session_title?: string;
  status: "approved" | "pending" | "rejected";
  /** Why the requirement was rejected; present only while it is rejected. */
  rejection_reason?: string | null;
  version: number;
  approved_at: string | null;
  created_at?: string;
  updated_at?: string;
  clarification_required: boolean;
  evaluation?: Evaluation;
  quality_evaluation?: QualityEvaluation;
  sources: {
    segment_id: string;
    filename: string;
    reference: Record<string, string | number>;
    original_text: string;
  }[];
};
export type EventItem = {
  sequence: number;
  version: number;
  action: string;
  at: string;
  /** The reason given with a rejection. */
  reason?: string;
  content?: Content;
};
let csrf = "";
/** The session's CSRF token, held in memory only (never in browser storage). */
export const setCsrf = (token: string | null | undefined) => {
  csrf = token ?? "";
};
const safe = new Set(["GET", "HEAD", "OPTIONS"]);
export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  let res: Response;
  const method = (options?.method ?? "GET").toUpperCase();
  const init: RequestInit | undefined =
    csrf && !safe.has(method)
      ? {
          ...options,
          headers: { ...(options?.headers as Record<string, string>), "X-CSRF-Token": csrf },
        }
      : options;
  try {
    res = await fetch("/api" + path, init);
  } catch {
    throw new Error(
      "Cannot reach the local backend. Check that Requirements Studio is running.",
    );
  }
  const data = await res.json().catch(() => null);
  if (res.status === 401 && !path.startsWith("/auth/"))
    window.dispatchEvent(new Event("auth-required"));
  if (!res.ok || data === null)
    throw new Error(
      typeof data?.detail === "string"
        ? data.detail
        : "The local server could not complete this request.",
    );
  return data as T;
}
export const json = (body: unknown, method = "POST"): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
export const errorMessage = (e: unknown) =>
  e instanceof Error ? e.message : "The operation failed.";
export const size = (n: number) =>
  n < 1024
    ? n + " B"
    : n < 1048576
      ? (n / 1024).toFixed(1) + " KB"
      : (n / 1048576).toFixed(1) + " MB";
export const date = (s: string) => new Date(s).toLocaleString();

export const visibleNumber = (r: RecordItem) =>
  Number.isInteger(r.session_number) && r.session_number > 0
    ? "REQ-" + String(r.session_number).padStart(3, "0")
    : r.requirement_id;

export const notEvaluated = "Not evaluated";
export const bands = [
  "Strongly supported",
  "Mostly supported",
  "Requires clarification",
  "Weakly supported",
];
/** A score is shown only when an evaluation actually succeeded for this content version. */
export const alignmentOf = (r: RecordItem) =>
  r.evaluation?.evaluation_status === "evaluated" &&
  r.evaluation.content_version === r.version &&
  typeof r.evaluation.alignment_score === "number"
    ? r.evaluation.alignment_score
    : null;
export const alignmentTone = (score: number | null) =>
  score === null
    ? "neutral"
    : score >= 90
      ? "strong"
      : score >= 40
        ? "partial"
        : "weak";
export const alignmentLabel = (r: RecordItem) =>
  alignmentOf(r) === null ? notEvaluated : (r.evaluation?.alignment_band ?? notEvaluated);
export const evaluationState = (r: RecordItem) =>
  r.evaluation && r.evaluation.content_version !== r.version
    ? "stale"
    : r.evaluation?.evaluation_status ?? "not evaluated";

export const duration = (seconds: number | null | undefined) => {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  if (seconds < 60) return seconds.toFixed(1) + "s";
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return m < 60 ? m + "m " + s + "s" : Math.floor(m / 60) + "h " + (m % 60) + "m";
};
export const number = (n: number | null | undefined) =>
  n === null || n === undefined ? "—" : n.toLocaleString("en-US");
/** Token totals are labelled by coverage so partial counts are never shown as complete. */
export const tokenCoverage = (u?: UsageTotals) =>
  !u || !u.tokens_available
    ? "unavailable"
    : (u.token_coverage ?? "partial");
export const shortDate = (s?: string | null) =>
  s
    ? new Date(s).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })
    : "—";
export const statusTone = (status: string) =>
  status === "approved" || status === "completed"
    ? "ok"
    : status === "rejected" || status === "failed"
      ? "bad"
      : status === "pending"
        ? "warn"
        : "info";
export const titleCase = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);
export const scoreTone = (score: number | null) =>
  score === null ? "neu" : score >= 70 ? "ok" : score >= 40 ? "warn" : "bad";
