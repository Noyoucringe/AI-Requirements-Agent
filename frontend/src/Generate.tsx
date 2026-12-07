import { useEffect, useRef, useState } from "react";
import {
  AudioLines,
  Check,
  FileText,
  Files,
  FolderOpen,
  Headphones,
  Layers,
  LoaderCircle,
  MessageSquare,
  Mic,
  Plus,
  Sheet,
  Sparkles,
  UploadCloud,
  Video,
  X,
} from "lucide-react";
import {
  api,
  errorMessage,
  size,
  type Kind,
  type Prefs,
  type Session,
} from "./api";
import { ContextPicker, emptyContext } from "./Projects";
import { Voice } from "./Voice";

const kinds: Kind[] = ["Text", "Voice", "Audio", "Word", "Excel", "Video"];
const icons = {
  Text: MessageSquare,
  Voice: Mic,
  Audio: Headphones,
  Word: FileText,
  Excel: Sheet,
  Video,
};
const formats = {
  Text: "",
  Voice: ".webm,.ogg,.m4a,.wav,.mp4",
  Audio: ".mp3,.wav,.m4a,.webm,.ogg",
  Word: ".docx",
  Excel: ".xlsx,.xls,.csv",
  Video: ".mp4,.mov,.mkv,.webm",
};
type Entry = { id: string; kind: Kind; file: File };
function Playback({ file }: { file: File }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const u = URL.createObjectURL(file);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);
  return <audio controls src={url} aria-label="Play recording" />;
}
export function Generate({
  prefs,
  onReview,
  onRecordingChange,
}: {
  prefs: Prefs | null;
  onReview: (id: string) => void;
  onRecordingChange?: (active: boolean) => void;
}) {
  const [association,setAssociation]=useState(emptyContext);
  const validContext=Object.values(association).every(Boolean);
  const [kind, setKind] = useState<Kind>("Word");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [context, setContext] = useState("");
  const [showContext, setShowContext] = useState(false);
  const [session, setSession] = useState<Session | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [drag, setDrag] = useState(false);
  const [recording, setRecording] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const running =
    !!session && ["queued", "processing", "failing"].includes(session.status);
  const busy = sending || running;
  const count = entries.length + Number(Boolean(context.trim()));
  const bytes =
    entries.reduce((sum, e) => sum + e.file.size, 0) + new Blob([context]).size;
  useEffect(() => {
    if (!running || !session) return;
    let live = true;
    const timer = setTimeout(async () => {
      try {
        const next = await api<Session>("/analyses/" + session.session_id);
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
  function add(files: File[], type: Kind) {
    setError("");
    if (entries.length + files.length > (prefs?.max_files ?? 10)) {
      setError("File count exceeds the session limit.");
      return;
    }
    for (const f of files) {
      const ext = "." + f.name.split(".").pop()?.toLowerCase();
      if (!formats[type].split(",").includes(ext)) {
        setError("Choose a supported " + type.toLowerCase() + " file.");
        return;
      }
      if (!f.size || f.size > (prefs?.max_file_mb ?? 100) * 1048576) {
        setError("The file is empty or exceeds the upload limit.");
        return;
      }
    }
    if (
      bytes + files.reduce((n, f) => n + f.size, 0) >
      (prefs?.max_total_mb ?? 250) * 1048576
    ) {
      setError("Session exceeds the total upload limit.");
      return;
    }
    setSession(null);
    setEntries((prev) => [
      ...prev,
      ...files.map((file) => ({ file, kind: type, id: crypto.randomUUID() })),
    ]);
  }
  async function generate() {
    setError("");
    setSending(true);
    setSession(null);
    if(!validContext){setError("Select a project, feature and release.");setSending(false);return;}
    const form = new FormData();
    Object.entries(association).forEach(([key,value])=>form.append(key,value));
    form.append("context", context);
    entries.forEach((e) => {
      form.append("files", e.file);
      form.append("kinds", e.kind.toLowerCase());
    });
    try {
      setSession(
        await api<Session>("/analyses", { method: "POST", body: form }),
      );
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSending(false);
    }
  }
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Generate requirements</h1>
          <p>
            Collect your sources and turn them into requirements for review.
          </p>
        </div>
      </div>
      <ContextPicker value={association} onChange={setAssociation} create disabled={busy||recording}/>
      <div className="workspace">
        <section className="panel source-panel">
          <div className="panel-title">
            <Layers />
            <h2>Select input source</h2>
          </div>
          <fieldset disabled={busy || recording}>
            <legend className="sr-only">Select input source</legend>
            <div className="source-grid">
              {kinds.map((k) => {
                const Icon = icons[k];
                return (
                  <button
                    key={k}
                    className={"source-card " + (kind === k ? "selected" : "")}
                    aria-pressed={kind === k}
                    onClick={() => {
                      setKind(k);
                      setDrag(false);
                      setError("");
                    }}
                  >
                    <Icon />
                    <span>{k}</span>
                    {kind === k && <Check size={13} className="tick" />}
                  </button>
                );
              })}
            </div>
          </fieldset>
          {kind === "Text" ? (
            <label className="field">
              Text input
              <textarea
                disabled={busy}
                maxLength={120000}
                value={context}
                onChange={(e) => {
                  setContext(e.target.value);
                  setSession(null);
                }}
                placeholder="Paste a conversation, brief, or stakeholder requirement…"
                rows={6}
              />
            </label>
          ) : kind === "Voice" ? (
            <fieldset disabled={busy}>
              <Voice
                onFile={(f) => add([f], "Voice")}
                onError={setError}
                onActive={(active) => {
                  setRecording(active);
                  onRecordingChange?.(active);
                }}
              />
            </fieldset>
          ) : (
            <>
              <input
                type="file"
                hidden
                ref={input}
                multiple
                accept={formats[kind]}
                onChange={(e) => {
                  add(Array.from(e.target.files ?? []), kind);
                  e.target.value = "";
                }}
              />
              <button
                disabled={busy}
                className={"drop-zone " + (drag ? "drag" : "")}
                onClick={() => input.current?.click()}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDrag(true);
                }}
                onDragLeave={() => setDrag(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDrag(false);
                  if (!busy) add(Array.from(e.dataTransfer.files), kind);
                }}
              >
                <span className="upload-icon">
                  <UploadCloud />
                </span>
                <strong>
                  Upload {kind}{" "}
                  {kind === "Audio" || kind === "Video" ? "recording" : "file"}
                </strong>
                <span>
                  Drag and drop or <u>browse files</u>
                </span>
                <small>
                  {formats[kind].split(",").join(" · ")}
                  {kind === "Video" ? " · speech only" : ""}
                </small>
              </button>
            </>
          )}
          {kind !== "Text" && (
            <>
              <button
                className="quiet context-link"
                disabled={busy}
                onClick={() => setShowContext(!showContext)}
              >
                <Plus size={15} />
                {showContext ? "Hide text context" : "Additional text context"}
              </button>
              {showContext && (
                <textarea
                  aria-label="Additional text context"
                  disabled={busy}
                  maxLength={120000}
                  value={context}
                  onChange={(e) => {
                    setContext(e.target.value);
                    setSession(null);
                  }}
                  placeholder="Add background or paste related notes…"
                  rows={3}
                />
              )}
            </>
          )}
        </section>
        <aside className="panel queue">
          <div className="panel-title">
            <Files />
            <h2>Source queue</h2>
            <span className="count">{count}</span>
          </div>
          {count === 0 ? (
            <div className="empty-queue">
              <FolderOpen />
              <strong>No sources added</strong>
              <p>Add files, text, or a voice note to start your analysis.</p>
            </div>
          ) : (
            <div className="queue-list">
              {context.trim() && (
                <div className="queue-row">
                  <MessageSquare />
                  <div>
                    <b>Text context</b>
                    <small>
                      {size(new Blob([context]).size)} ·{" "}
                      {session?.sources?.find((s) => s.source_type === "text")
                        ?.status ?? "Queued"}
                    </small>
                  </div>
                  <button
                    className="icon"
                    disabled={busy}
                    aria-label="Remove text"
                    onClick={() => {
                      setContext("");
                      setSession(null);
                    }}
                  >
                    <X />
                  </button>
                </div>
              )}
              {entries.map((e, i) => {
                const Icon = icons[e.kind];
                return (
                  <div key={e.id}>
                    <div className="queue-row">
                      <Icon />
                      <div>
                        <b>{e.file.name}</b>
                        <small>
                          {e.kind} · {size(e.file.size)} ·{" "}
                          {session?.sources?.filter(
                            (s) => s.source_type !== "text",
                          )[i]?.status ?? "Queued"}
                        </small>
                      </div>
                      <button
                        className="icon"
                        disabled={busy}
                        aria-label={"Remove " + e.file.name}
                        onClick={() => {
                          setEntries((prev) =>
                            prev.filter((row) => row.id !== e.id),
                          );
                          setSession(null);
                        }}
                      >
                        <X />
                      </button>
                    </div>
                    {e.kind === "Voice" && <Playback file={e.file} />}
                  </div>
                );
              })}
            </div>
          )}
          <div className="queue-bottom">
            <div className="kv">
              <span>Total size</span>
              <b>{size(bytes)}</b>
            </div>
            <button
              className="primary full"
              disabled={!count || busy || recording || !validContext}
              onClick={generate}
            >
              {busy ? <LoaderCircle /> : <Sparkles />}
              {busy
                ? sending
                  ? "Uploading…"
                  : session?.stage
                : "Generate Requirements"}
            </button>
            <p className="privacy">
              <AudioLines />
              {prefs?.local
                ? "Extraction uses the configured local model."
                : "Cloud inference sends extracted text to the configured provider. Use synthetic data until authorized."}
            </p>
              {prefs && !prefs.configured && <p className="notice">Set LLM_API_KEY in the local .env file and restart the backend to enable generation.</p>}
          </div>
        </aside>
      </div>
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
      {session && (
        <div
          className={"notice " + (session.status === "failed" ? "error" : "")}
          role="status"
        >
          <div>
            <strong>{session.stage}</strong>
            <p>
              {session.error ??
                (session.status === "completed"
                  ? session.count + " requirements extracted."
                  : session.session_title || "Analysis in progress")}
            </p>
          </div>
          {session.status === "completed" && (
            <button onClick={() => onReview(session.session_id)}>
              Open review
            </button>
          )}
        </div>
      )}
    </>
  );
}
