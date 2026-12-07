import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  AlertTriangle,
  Boxes,
  Check,
  ClipboardCheck,
  FileText,
  GitBranch,
  GitMerge,
  Headphones,
  Lightbulb,
  ListChecks,
  MessageSquare,
  MessagesSquare,
  Mic,
  Plus,
  RotateCcw,
  Settings2,
  Sheet,
  Sparkles,
  Ticket,
  UploadCloud,
  Video,
  Workflow,
  X,
  type LucideIcon,
} from "lucide-react";
import {
  api,
  duration,
  errorMessage,
  size,
  type Kind,
  type Prefs,
  type RecordItem,
  type Session,
} from "./api";
import { ContextPicker, useCatalog, type Context } from "./Projects";
import { inProject } from "./scope";
import { Note, PageHeader, Panel, Soon, Status } from "./ui";
import { Voice } from "./Voice";

const MAX_TEXT = 120000;
const icons: Record<Kind, LucideIcon> = {
  Text: MessageSquare,
  Voice: Mic,
  Audio: Headphones,
  Word: FileText,
  Excel: Sheet,
  Video,
};
const badge: Record<Kind, [string, string]> = {
  Text: ["TXT", "ic-t"],
  Voice: ["MIC", "ic-a"],
  Audio: ["AUD", "ic-a"],
  Word: ["DOC", "ic-w"],
  Excel: ["XLS", "ic-x"],
  Video: ["VID", "ic-v"],
};
/** Extensions accepted by the API for each source kind. */
export const formats: Record<Exclude<Kind, "Text">, string[]> = {
  Word: [".docx"],
  Excel: [".xlsx", ".xls", ".csv"],
  Audio: [".mp3", ".wav", ".m4a", ".webm", ".ogg"],
  Voice: [".webm", ".ogg", ".m4a", ".wav", ".mp4"],
  Video: [".mp4", ".mov", ".mkv", ".webm"],
};
const uploadKinds: Exclude<Kind, "Text" | "Voice">[] = ["Word", "Excel", "Audio", "Video"];
const accept = [...new Set(Object.values(formats).flat())].join(",");
const extension = (name: string) => "." + (name.split(".").pop() ?? "").toLowerCase();
/** The kind an uploaded file is treated as by default; ambiguous media can be changed. */
export function detect(name: string): Kind | null {
  const ext = extension(name);
  if (formats.Word.includes(ext)) return "Word";
  if (formats.Excel.includes(ext)) return "Excel";
  if ([".mp4", ".mov", ".mkv"].includes(ext)) return "Video";
  if (formats.Audio.includes(ext)) return "Audio";
  return null;
}
const choices = (name: string) =>
  (["Audio", "Voice", "Video"] as const).filter((k) => formats[k].includes(extension(name)));

type Entry = { id: string; kind: Kind; file: File };

const stages = [
  "Queued",
  "Extracting sources",
  "Analyzing context",
  "Consolidating requirements",
  "Evaluating context alignment",
  "Saving requirements",
  "Ready for review",
];
/** Maps the backend's reported stage text to a step; unknown text keeps the last known step. */
function stageIndex(stage: string) {
  if (stage.startsWith("Queued")) return 0;
  if (stage.startsWith("Extracting")) return 1;
  if (stage.startsWith("Analyzing")) return 2;
  if (stage.startsWith("Consolidating")) return 3;
  if (stage.startsWith("Evaluating")) return 4;
  if (stage.startsWith("Saving")) return 5;
  if (stage.startsWith("Ready")) return 6;
  return -1;
}

function Playback({ file }: { file: File }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const u = URL.createObjectURL(file);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);
  return <audio controls src={url} aria-label={"Play " + file.name} />;
}

function useElapsed(session: Session | null, running: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);
  if (!session?.created_at) return null;
  const start = Date.parse(session.created_at);
  const end = running ? now : Date.parse(session.updated_at ?? "") || now;
  return Number.isFinite(start) ? Math.max(0, (end - start) / 1000) : null;
}

const connected: [LucideIcon, string][] = [
  [Ticket, "Jira"],
  [Boxes, "Azure DevOps"],
  [GitBranch, "GitHub"],
  [GitMerge, "GitLab"],
  [MessagesSquare, "Microsoft Teams"],
  [Workflow, "CI/CD pipelines"],
  [ClipboardCheck, "Test management"],
];

export function Generate({
  prefs,
  context: association,
  onContext,
  onBusy,
  onReview,
  onSettings,
  onCreateProject,
}: {
  prefs: Prefs | null;
  context: Context;
  onContext: (c: Context) => void;
  onBusy?: (busy: boolean) => void;
  onReview: (id: string) => void;
  onSettings?: () => void;
  onCreateProject?: () => void;
}) {
  const { catalog } = useCatalog();
  const validContext = Object.values(association).every(Boolean);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [text, setText] = useState("");
  const [notes, setNotes] = useState("");
  const [mode, setMode] = useState<"write" | "talk">("write");
  const [session, setSession] = useState<Session | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [drag, setDrag] = useState(false);
  const [recording, setRecording] = useState(false);
  const [results, setResults] = useState<RecordItem[] | null>(null);
  const reached = useRef(0);
  const input = useRef<HTMLInputElement>(null);
  const running = !!session && ["queued", "processing", "failing"].includes(session.status);
  const finished = !!session && !running;
  const busy = sending || running;
  const context = [text.trim(), notes.trim() && "Additional stakeholder notes:\n" + notes.trim()]
    .filter(Boolean)
    .join("\n\n");
  const textBytes = new Blob([context]).size;
  const count = entries.length + Number(Boolean(context));
  const bytes = entries.reduce((sum, e) => sum + e.file.size, 0) + textBytes;
  const maxFiles = prefs?.max_files ?? 10;
  const maxFile = prefs?.max_file_mb ?? 100;
  const maxTotal = prefs?.max_total_mb ?? 250;
  const tooLong = context.length > MAX_TEXT;
  const elapsed = useElapsed(session, running);

  useEffect(() => {
    onBusy?.(busy || recording || count > 0);
  }, [busy, recording, count, onBusy]);

  useEffect(() => {
    if (!running || !session) return;
    let live = true;
    const timer = setTimeout(async () => {
      try {
        // A running analysis keeps the project it was submitted for.
        const next = await api<Session>(inProject("/analyses/" + session.session_id, session.project_id));
        if (live) {
          setSession(next);
          setError("");
        }
      } catch (e) {
        if (live) {
          setError(errorMessage(e));
          setSession({ ...session });
        }
      }
    }, 850);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [running, session]);

  useEffect(() => {
    if (session?.status !== "completed") return;
    let live = true;
    api<RecordItem[]>(
      inProject("/requirements?session_id=" + encodeURIComponent(session.session_id), session.project_id),
    )
      .then((rows) => {
        if (live) setResults(rows);
      })
      .catch((e) => {
        if (live) setError(errorMessage(e));
      });
    return () => {
      live = false;
    };
  }, [session?.status, session?.session_id, session?.project_id]);

  const current = session ? stageIndex(session.stage) : -1;
  if (current > reached.current) reached.current = current;
  const step = current >= 0 ? current : reached.current;

  function reset(keep = false) {
    setSession(null);
    setResults(null);
    reached.current = 0;
    if (!keep) {
      setEntries([]);
      setText("");
      setNotes("");
    }
  }

  function add(files: File[], forced?: Kind) {
    setError("");
    if (!files.length) return;
    if (finished) reset(true);
    if (entries.length + files.length > maxFiles) {
      setError(`You can add up to ${maxFiles} files to one analysis.`);
      return;
    }
    const rows: Entry[] = [];
    for (const file of files) {
      const kind = forced ?? detect(file.name);
      if (!kind) {
        setError(`${file.name} is not a supported format. Use Word, Excel, audio or video files.`);
        return;
      }
      if (!file.size) {
        setError(`${file.name} is empty.`);
        return;
      }
      if (file.size > maxFile * 1048576) {
        setError(`${file.name} exceeds the ${maxFile} MB per-file limit.`);
        return;
      }
      rows.push({ file, kind, id: crypto.randomUUID() });
    }
    if (bytes + rows.reduce((n, r) => n + r.file.size, 0) > maxTotal * 1048576) {
      setError(`These files would exceed the ${maxTotal} MB total limit for one analysis.`);
      return;
    }
    setEntries((prev) => [...prev, ...rows]);
  }

  async function generate() {
    setError("");
    if (!validContext) {
      setError("Select a project, feature and release.");
      return;
    }
    if (tooLong) {
      setError(`Text context is limited to ${MAX_TEXT.toLocaleString()} characters.`);
      return;
    }
    setSending(true);
    reset(true);
    const form = new FormData();
    Object.entries(association).forEach(([key, value]) => form.append(key, value));
    form.append("context", context);
    entries.forEach((e) => {
      form.append("files", e.file);
      form.append("kinds", e.kind.toLowerCase());
    });
    try {
      setSession(await api<Session>("/analyses", { method: "POST", body: form }));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSending(false);
    }
  }

  const sourceStatus = (i: number | "text") =>
    i === "text"
      ? session?.sources?.find((s) => s.source_type === "text")?.status
      : session?.sources?.filter((s) => s.source_type !== "text")[i]?.status;

  const clarifications = useMemo(
    () =>
      (results ?? []).flatMap((r) =>
        [...(r.clarification_notes ?? []), ...(r.evaluation?.clarification_questions ?? [])].map(
          (q, i) => ({ key: r.requirement_id + i, id: r.requirement_id, title: r.title, q }),
        ),
      ),
    [results],
  );
  const names = {
    project: catalog.projects.find((p) => p.project_id === association.project_id)?.name,
    feature: catalog.features.find((f) => f.feature_id === association.feature_id)?.name,
    release: catalog.releases.find((r) => r.release_id === association.release_id)?.name,
  };
  const modalities = [
    ...new Set([...(context ? ["Text"] : []), ...entries.map((e) => e.kind)]),
  ];
  const gate = !validContext
    ? "Select a project, feature and release to enable generation."
    : recording
      ? "Stop the recording to add it as a source."
      : !count
        ? "Add at least one source: a file, a recording or written context."
        : tooLong
          ? `Text context is limited to ${MAX_TEXT.toLocaleString()} characters.`
          : "";

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDrag(false);
    if (!busy) add(Array.from(e.dataTransfer.files));
  };

  const queue = (
    <Panel
      title="Source queue"
      icon={ListChecks}
      actions={<span className="chip">{count}</span>}
      bodyClass="panel-b"
    >
      {count === 0 ? (
        <p className="meta">No sources yet. Files, recordings and written context appear here.</p>
      ) : (
        <ul className="src-status" aria-label="Source status">
          {context && (
            <li>
              <span>Written context · {size(textBytes)}</span>
              <Status value={sourceStatus("text") ?? (session ? "queued" : "ready")} />
            </li>
          )}
          {entries.map((e, i) => (
            <li key={e.id}>
              <span title={e.file.name}>
                {e.kind} · {e.file.name}
              </span>
              <Status value={sourceStatus(i) ?? (session ? "queued" : "ready")} />
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );

  const clarificationPanel = (
    <Panel
      title="Clarifications needed"
      icon={Lightbulb}
      actions={results && <span className="chip">{clarifications.length}</span>}
      bodyClass=""
    >
      {!results ? (
        <p className="meta panel-b">
          Open questions from the analysis appear here once requirements are generated.
        </p>
      ) : clarifications.length === 0 ? (
        <p className="meta panel-b">The analysis raised no open questions.</p>
      ) : (
        <ul className="clar-list">
          {clarifications.slice(0, 8).map((c) => (
            <li key={c.key}>
              <button
                type="button"
                className="clar linkish"
                onClick={() => session && onReview(session.session_id)}
              >
                <span className="clar-q">{c.q}</span>
                <span className="meta">
                  {c.id} · {c.title}
                </span>
              </button>
            </li>
          ))}
          {clarifications.length > 8 && (
            <li className="meta panel-b">
              {clarifications.length - 8} more in Review.
            </li>
          )}
        </ul>
      )}
    </Panel>
  );

  const failedStep = session?.status === "failed" || session?.status === "failing";

  return (
    <>
      <PageHeader
        title="AI-Assisted Setup"
        description="Combine documents, spreadsheets, recordings and written context, then generate traceable requirements for review."
        actions={
          <button type="button" className="btn" onClick={onCreateProject}>
            <Plus aria-hidden />
            Create New Project
          </button>
        }
      />
      <Panel
        title="Generation context"
        description="Requirements are saved to the selected project, feature and release."
        className="mb-lg"
      >
        <ContextPicker
          value={association}
          onChange={onContext}
          create
          disabled={busy || recording}
        />
      </Panel>

      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}

      {session ? (
        <div className="ws run">
          <section className="panel run-panel" aria-labelledby="run-title">
            <div className="panel-h">
              <div className="grow">
                <h2 className="ch" id="run-title">
                  {running
                    ? "Processing analysis"
                    : session.status === "completed"
                      ? "Analysis complete"
                      : "Analysis failed"}
                </h2>
                <p className="meta">
                  {session.session_title || "Analysis"} · {session.source_count} source
                  {session.source_count === 1 ? "" : "s"}
                  {elapsed !== null && <> · {duration(elapsed)} elapsed</>}
                </p>
              </div>
              <Status value={session.status} />
            </div>
            {running && (
              <div className="indet" role="progressbar" aria-label="Analysis in progress">
                <i />
              </div>
            )}
            <div className="run-body">
              <ol className="stages" aria-label="Processing stages">
                {stages.map((label, i) => {
                  const state =
                    session.status === "completed"
                      ? "done"
                      : failedStep && i === step
                        ? "failed"
                        : i < step
                          ? "done"
                          : i === step
                            ? "active"
                            : "";
                  const detail =
                    i === 1 && i === step && running && session.stage.startsWith("Extracting")
                      ? session.stage.replace("Extracting ", "")
                      : i === step && running && i !== 1 && session.stage !== label
                        ? session.stage
                        : "";
                  return (
                    <li className={"stage " + state} key={label}>
                      <span className="stage-ic" aria-hidden>
                        {state === "done" ? (
                          <Check />
                        ) : state === "failed" ? (
                          <X />
                        ) : state === "active" ? (
                          <span className="spin" />
                        ) : (
                          i + 1
                        )}
                      </span>
                      <div>
                        <span className="stage-t">
                          {i === 1 && entries.some((e) => ["Voice", "Audio", "Video"].includes(e.kind))
                            ? "Extracting and transcribing sources"
                            : label}
                        </span>
                        <span className="sr-only">
                          {state === "done"
                            ? " completed"
                            : state === "active"
                              ? " in progress"
                              : state === "failed"
                                ? " failed"
                                : " not started"}
                        </span>
                        {detail && <p className="meta">{detail}</p>}
                      </div>
                    </li>
                  );
                })}
              </ol>
              <div className="stack-v gap">
                <div>
                  <span className="meta">Current stage</span>
                  <p className="und-v" aria-live="polite">
                    {session.stage}
                  </p>
                </div>
                {session.status === "completed" && (
                  <div>
                    <span className="meta">Requirements extracted</span>
                    <p className="und-v">{session.count}</p>
                  </div>
                )}
                {session.error && (
                  <Note tone="bad">
                    {session.error}
                    {onSettings && (
                      <>
                        {" "}
                        <button type="button" className="linkbtn" onClick={onSettings}>
                          Check AI Settings
                        </button>
                      </>
                    )}
                  </Note>
                )}
                {session.evaluation_error && (
                  <Note tone="warn">{session.evaluation_error}</Note>
                )}
                {running && (
                  <p className="meta">
                    Processing time depends on source length and the provider. You can leave this
                    page; the analysis continues and its progress is kept here.
                  </p>
                )}
              </div>
            </div>
            <div className="run-foot">
              {session.status === "completed" && (
                <button
                  type="button"
                  className="btn primary"
                  onClick={() => onReview(session.session_id)}
                >
                  Review requirements
                </button>
              )}
              {session.status === "failed" && (
                <button type="button" className="btn primary" onClick={() => reset(true)}>
                  <RotateCcw aria-hidden />
                  Edit sources and retry
                </button>
              )}
              {finished && (
                <button type="button" className="btn" onClick={() => reset()}>
                  Start a new analysis
                </button>
              )}
            </div>
          </section>
          <div className="ws-side">
            {queue}
            {clarificationPanel}
          </div>
        </div>
      ) : (
        <div className="ws">
          <Panel
            title="Upload sources"
            icon={UploadCloud}
            description="Word, Excel, audio and video files"
          >
            <div className="stack-v gap">
              <input
                type="file"
                hidden
                ref={input}
                multiple
                accept={accept}
                aria-label="Choose source files"
                data-testid="file-input"
                onChange={(e) => {
                  add(Array.from(e.target.files ?? []));
                  e.target.value = "";
                }}
              />
              <button
                type="button"
                disabled={busy}
                className={"drop" + (drag ? " over" : "")}
                onClick={() => input.current?.click()}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDrag(true);
                }}
                onDragLeave={() => setDrag(false)}
                onDrop={onDrop}
              >
                <span className="drop-ic" aria-hidden>
                  <UploadCloud />
                </span>
                <span>
                  Drag files here or <b>browse</b>
                </span>
                <span className="meta">
                  {prefs
                    ? `Up to ${maxFiles} files · ${maxFile} MB each · ${maxTotal} MB total`
                    : "Loading upload limits…"}
                </span>
              </button>
              <div className="fmt" aria-label="Accepted formats">
                {uploadKinds.map((k) => {
                  const Icon = icons[k];
                  return (
                    <div className="fmt-r" key={k}>
                      <Icon aria-hidden />
                      <span className="grow">{k}</span>
                      <span className="meta">{formats[k].join(" ")}</span>
                    </div>
                  );
                })}
              </div>
              {entries.length > 0 && (
                <ul className="q-list" aria-label="Uploaded sources">
                  {entries.map((e) => {
                    const options = choices(e.file.name);
                    return (
                      <li className="q-item col" key={e.id}>
                        <div className="row">
                          <span className={"q-ic " + badge[e.kind][1]} aria-hidden>
                            {badge[e.kind][0]}
                          </span>
                          <div className="grow" style={{ minWidth: 0 }}>
                            <span className="q-name" title={e.file.name}>
                              {e.file.name}
                            </span>
                            <span className="meta">
                              {e.kind} · {size(e.file.size)}
                            </span>
                          </div>
                          <button
                            type="button"
                            className="iconbtn"
                            disabled={busy}
                            aria-label={"Remove " + e.file.name}
                            onClick={() =>
                              setEntries((prev) => prev.filter((row) => row.id !== e.id))
                            }
                          >
                            <X />
                          </button>
                        </div>
                        {options.length > 1 && e.kind !== "Voice" && (
                          <label className="row meta">
                            Treat as
                            <select
                              className="select sm"
                              value={e.kind}
                              aria-label={"Source type for " + e.file.name}
                              onChange={(ev) =>
                                setEntries((prev) =>
                                  prev.map((row) =>
                                    row.id === e.id ? { ...row, kind: ev.target.value as Kind } : row,
                                  ),
                                )
                              }
                            >
                              {options
                                .filter((o) => o !== "Voice")
                                .map((o) => (
                                  <option key={o}>{o}</option>
                                ))}
                            </select>
                          </label>
                        )}
                        {e.kind === "Voice" && <Playback file={e.file} />}
                      </li>
                    );
                  })}
                </ul>
              )}
              <div className="usage-meter" aria-label="Upload usage">
                <div className="row">
                  <span>Files</span>
                  <b>
                    {entries.length} / {maxFiles}
                  </b>
                </div>
                <div className="row">
                  <span>Total size</span>
                  <b>
                    {size(bytes)} / {maxTotal} MB
                  </b>
                </div>
              </div>
            </div>
          </Panel>

          <section className="panel" aria-labelledby="describe-title">
            <div className="panel-h">
              <Sparkles aria-hidden />
              <div className="grow">
                <h2 className="ch" id="describe-title">
                  Describe the need
                </h2>
                <p className="meta">Write context or record a spoken description.</p>
              </div>
            </div>
            <div className="tabs" role="tablist" aria-label="Input method" style={{ padding: "0 12px" }}>
              <button
                type="button"
                role="tab"
                aria-selected={mode === "write"}
                className={"tab" + (mode === "write" ? " on" : "")}
                onClick={() => setMode("write")}
              >
                <MessageSquare aria-hidden className="ic" />
                Write context
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === "talk"}
                className={"tab" + (mode === "talk" ? " on" : "")}
                onClick={() => setMode("talk")}
              >
                <Mic aria-hidden className="ic" />
                Start talking
                {recording && <span className="rec-dot" aria-label="Recording" />}
              </button>
            </div>
            <div className="panel-b stack-v gap">
              {/* The recorder stays mounted so switching tabs never interrupts a recording. */}
              <div hidden={mode !== "talk"}>
                <Voice
                  disabled={busy}
                  onFile={(f) => add([f], "Voice")}
                  onError={setError}
                  onActive={setRecording}
                />
                {entries.some((e) => e.kind === "Voice") && (
                  <p className="meta">
                    Recordings are listed under Upload sources, where you can play or remove them.
                  </p>
                )}
              </div>
              <div hidden={mode !== "write"} className="stack-v gap">
                <div className="field">
                  <label htmlFor="ctx-text">Text context</label>
                  <textarea
                    id="ctx-text"
                    className="textarea"
                    disabled={busy}
                    rows={8}
                    value={text}
                    onChange={(e) => {
                      setText(e.target.value);
                      if (finished) reset(true);
                    }}
                    placeholder="Paste a brief, meeting notes or a stakeholder conversation…"
                  />
                </div>
                <div className="field">
                  <label htmlFor="ctx-notes">Additional stakeholder notes</label>
                  <textarea
                    id="ctx-notes"
                    className="textarea"
                    disabled={busy}
                    rows={3}
                    value={notes}
                    onChange={(e) => {
                      setNotes(e.target.value);
                      if (finished) reset(true);
                    }}
                    placeholder="Constraints, priorities or decisions not captured elsewhere…"
                  />
                </div>
                <div className="row meta" style={{ justifyContent: "space-between" }}>
                  <span className={tooLong ? "err-text" : ""}>
                    {context.length.toLocaleString()} / {MAX_TEXT.toLocaleString()} characters
                  </span>
                  {context && (
                    <button
                      type="button"
                      className="linkbtn"
                      disabled={busy}
                      onClick={() => {
                        setText("");
                        setNotes("");
                      }}
                    >
                      Remove text
                    </button>
                  )}
                </div>
              </div>
              <p className="meta">
                {prefs?.local
                  ? "Analysis uses the configured local model. Recordings are transcribed on this server."
                  : "Cloud inference sends extracted text to the configured provider. Use synthetic or authorized data only."}
              </p>
            </div>
          </section>

          <div className="ws-side">
            <Panel title="Import from connected systems" bodyClass="">
              <ul className="sys-list compact">
                {connected.map(([Icon, label]) => (
                  <li key={label}>
                    <Icon aria-hidden />
                    <span className="grow">{label}</span>
                    <Soon />
                  </li>
                ))}
              </ul>
              <p className="meta panel-b" style={{ paddingTop: 0 }}>
                Integrations are planned. No external systems are connected.
              </p>
            </Panel>
            {queue}
            {clarificationPanel}
          </div>
        </div>
      )}

      <Panel title="AI understanding" description="What this analysis will use, from your selections and sources." className="mb-lg" bodyClass="">
        <div className="und">
          {(
            [
              ["Project", names.project],
              ["Feature", names.feature],
              ["Release", names.release],
              ["Sources", count ? `${count} source${count === 1 ? "" : "s"}` : undefined],
              ["Modalities", modalities.join(", ") || undefined],
              [
                "Inference",
                prefs ? `${prefs.provider_label} · ${prefs.model || "no model"}` : undefined,
              ],
              [
                "Requirements",
                session?.status === "completed" ? String(session.count) : undefined,
              ],
              [
                "Alignment evaluated",
                session?.status === "completed" && session.evaluated_count !== undefined
                  ? `${session.evaluated_count} of ${session.count}`
                  : undefined,
              ],
            ] as [string, string | undefined][]
          ).map(([label, value]) => (
            <div className={"und-c" + (value ? "" : " na")} key={label}>
              <span className="meta">{label}</span>
              <p className="und-v">{value ?? "Not yet available"}</p>
            </div>
          ))}
        </div>
      </Panel>

      <Panel
        title="AI recommended setup"
        actions={<Soon label="Planned capability" />}
        bodyClass=""
        className="mb-lg"
      >
        <div className="recs">
          {[
            ["Suggested features", "Feature breakdown proposed from your sources."],
            ["Suggested releases", "Release grouping based on priority and dependencies."],
            ["Test strategy", "Initial test approach for the generated requirements."],
            ["Risk areas", "Gaps and risks highlighted for early review."],
          ].map(([title, text]) => (
            <div className="rec-r" key={title}>
              <AlertTriangle aria-hidden />
              <div>
                <b>{title}</b>
                <span>{text} Not available in this release.</span>
              </div>
            </div>
          ))}
        </div>
      </Panel>

      {!session && (
        <div className="actionbar">
          <div className="grow meta" role="status">
            {gate ||
              `${count} source${count === 1 ? "" : "s"} ready · ${size(bytes)}`}
            {prefs && !prefs.configured && (
              <>
                {" "}
                · The AI provider is not configured.{" "}
                {onSettings && (
                  <button type="button" className="linkbtn" onClick={onSettings}>
                    <Settings2 aria-hidden className="ic" /> Open AI Settings
                  </button>
                )}
              </>
            )}
          </div>
          <button
            type="button"
            className="btn primary"
            disabled={!!gate || busy}
            onClick={generate}
          >
            {sending ? <span className="spin" aria-hidden /> : <Sparkles aria-hidden />}
            {sending ? "Uploading…" : "Generate Requirements"}
          </button>
        </div>
      )}
    </>
  );
}
