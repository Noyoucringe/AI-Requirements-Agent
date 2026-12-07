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
export type Prefs = {
  model: string;
  provider: string;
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
export type Session = {
  session_id: string;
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
