export const categories = [
  "Functional",
  "Non-functional",
  "Constraint",
  "Business",
  "Interface",
  "Data",
];
export type Kind = "Text" | "Voice" | "Audio" | "Word" | "Excel" | "Video";
export type Page = "Generate" | "Review" | "Approved" | "Projects";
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
export type Evaluation = {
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
};
export type Session = {
  session_id: string;
  usage?: UsageTotals;
  evaluated_count?: number;
  unevaluated_count?: number;
  project_id?:string; feature_id?:string; release_id?:string;
  session_title?: string;
  created_at: string;
  status: string;
  stage: string;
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
export type Content = {
  title: string;
  category: string;
  description: string;
  acceptance_criteria: Criterion[];
  clarification_notes: string[];
};
export type RecordItem = Content & {
  session_number: number;
  sequence: number;
  requirement_id: string;
  session_id: string;
  project_id?:string; feature_id?:string; release_id?:string;
  session_title?: string;
  status: "approved" | "pending" | "rejected";
  version: number;
  approved_at: string | null;
  clarification_required: boolean;
  evaluation?: Evaluation;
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
  content?: Content;
};
export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch("/api" + path, options);
  } catch {
    throw new Error(
      "Cannot reach the local backend. Check that Requirements Studio is running.",
    );
  }
  const data = await res.json().catch(() => null);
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

export const visibleNumber = (r: RecordItem) => r.requirement_id;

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
  r.evaluation?.evaluation_status ?? "not evaluated";
