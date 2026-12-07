import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CircleHelp,
  ClipboardCheck,
  FileText,
  History,
  Info,
  LockKeyhole,
  Pencil,
  Plus,
  Quote,
  RefreshCw,
  ScanSearch,
  Search,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import {
  alignmentLabel,
  alignmentOf,
  api,
  bands,
  categories,
  date,
  errorMessage,
  evaluationState,
  json,
  notEvaluated,
  number,
  scoreTone,
  shortDate,
  type Content,
  type EventItem,
  type RecordItem,
  type Session,
  visibleNumber,
} from "./api";
import { ContextPicker, contextNames, useCatalog, type Context } from "./Projects";
import { inProject } from "./scope";
import {
  Confirm,
  Drawer,
  Empty,
  Note,
  PageHeader,
  ScorePill,
  Spinner,
  Status,
} from "./ui";

/** Rubric ceilings, matching backend/app/evaluation.py. */
const RUBRIC: Record<string, number> = {
  source_grounding: 40,
  semantic_faithfulness: 30,
  specificity: 20,
  assumption_independence: 10,
};
const label = (k: string) => k.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
type Catalog = ReturnType<typeof useCatalog>["catalog"];

function content(r: RecordItem): Content {
  return {
    title: r.title,
    category: r.category,
    description: r.description,
    acceptance_criteria: r.acceptance_criteria,
    clarification_notes: r.clarification_notes,
  };
}

function Criteria({ value }: { value: Content }) {
  if (!value.acceptance_criteria.length) return <p className="meta">None recorded.</p>;
  return (
    <ol className="ac-list">
      {value.acceptance_criteria.map((c, i) => (
        <li key={i}>
          {c.description}
          <span className={"ac-k " + c.origin}>{c.origin === "explicit" ? "Explicit" : "Suggested"}</span>
        </li>
      ))}
    </ol>
  );
}

function Flags({
  kind,
  title,
  icon: Icon,
  values,
}: {
  kind: "q" | "a" | "u";
  title: string;
  icon: typeof Info;
  values: string[];
}) {
  if (!values.length) return null;
  return (
    <div className={"flag-sec " + kind}>
      <h3 className="dsec-h">
        <Icon aria-hidden />
        {title}
      </h3>
      <ul>
        {values.map((v, i) => (
          <li key={i}>{v}</li>
        ))}
      </ul>
    </div>
  );
}

function ScoreBox({ item }: { item: RecordItem }) {
  const ev = item.evaluation;
  const score = alignmentOf(item);
  const tone = scoreTone(score);
  return (
    <section className={"score-box " + (score === null ? "neutral" : tone)} aria-labelledby="ca-h">
      <h3 className="ch" id="ca-h">
        Context alignment
      </h3>
      <p className="meta">
        Status · {evaluationState(item)}
        {ev && <> · Content v{ev.content_version}</>}
      </p>
      <div className="score-num">
        <b>{score === null ? "--" : score}</b>
        <span>/ 100</span>
      </div>
      <p className="score-label row">
        <span className={"bar grow " + tone} aria-hidden>
          <i style={{ width: (score ?? 0) + "%" }} />
        </span>
        <span className="meta">{alignmentLabel(item)}</span>
      </p>
      {score !== null && ev?.components && (
        <dl className="dims mt">
          {Object.entries(ev.components).map(([k, n]) => (
            <div key={k}>
              <dt>{label(k)}</dt>
              <dd>
                <span className="bar" aria-hidden>
                  <i style={{ width: (n / (RUBRIC[k] ?? 100)) * 100 + "%" }} />
                </span>
                {n} / {RUBRIC[k] ?? "?"}
              </dd>
            </div>
          ))}
        </dl>
      )}
      <p className="score-sum">
        {score === null
          ? ev?.error ??
            (ev?.alignment_reason ||
              "No evaluation has been recorded for this content version.")
          : ev?.alignment_reason}
      </p>
      {score !== null && ev?.score_caps?.length ? (
        <p className="score-sum">Score limits applied: {ev.score_caps.join("; ")}</p>
      ) : null}
      {(ev?.evaluator_model || ev?.evaluated_at) && (
        <p className="meta mt-sm">
          {[ev?.evaluator_model, ev?.evaluated_at && date(ev.evaluated_at)].filter(Boolean).join(" · ")}
        </p>
      )}
      <p className="score-notice">
        <Info aria-hidden />
        <span>
          The Context Alignment Score is a heuristic review aid, not a calibrated probability of
          correctness. It never approves a requirement. Confirm every requirement against its
          source evidence.
        </span>
      </p>
    </section>
  );
}

function Evidence({ item }: { item: RecordItem }) {
  if (!item.sources.length) return <p className="meta">No verified quotations.</p>;
  return (
    <div className="ev-list">
      {item.sources.map((s, i) => (
        <figure className="ev" key={i}>
          <blockquote>{s.original_text}</blockquote>
          <figcaption className="meta">
            <FileText aria-hidden className="ic" /> {s.filename} ·{" "}
            {Object.entries(s.reference)
              .filter(([k]) => k !== "offset")
              .map(([k, v]) => k.replaceAll("_", " ") + " " + v)
              .join(" · ")}{" "}
            · {s.segment_id}
          </figcaption>
        </figure>
      ))}
    </div>
  );
}

function HistoryDrawer({ item, onClose }: { item: RecordItem; onClose: () => void }) {
  const [events, setEvents] = useState<EventItem[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<EventItem[]>(
      inProject("/requirements/" + item.requirement_id + "/history", item.project_id),
    )
      .then(setEvents)
      .catch((e) => setError(errorMessage(e)));
  }, [item.requirement_id, item.project_id]);
  return (
    <Drawer
      title="Revision history"
      subtitle={visibleNumber(item) + " · " + item.title}
      onClose={onClose}
    >
      {error && (
        <Note tone="bad" role="alert">
          {error}
        </Note>
      )}
      {!events && !error && <Spinner label="Loading history…" />}
      {events && (
        <ol className="tl">
          {events.map((e) => (
            <li key={e.sequence}>
              <span
                className={
                  "tl-dot " +
                  (e.action === "approved" ? "ok" : e.action === "rejected" ? "bad" : "info")
                }
                aria-hidden
              />
              <div className="row meta">
                <b>v{e.version}</b> · {e.action} · {date(e.at)}
              </div>
              {e.content ? (
                <details className="history-entry tl-card mt-sm">
                  <summary>{e.content.title}</summary>
                  <p className="t2">{e.content.description}</p>
                  <Criteria value={e.content} />
                </details>
              ) : (
                <p className="meta">Review status changed to {e.action}.</p>
              )}
            </li>
          ))}
        </ol>
      )}
      <p className="meta mt">
        Alignment scores apply only to the content version they were computed for.
      </p>
    </Drawer>
  );
}

function RewriteDrawer({
  item,
  onClose,
  onSaved,
}: {
  item: RecordItem;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [draft, setDraft] = useState<Content>(() => structuredClone(content(item)));
  const [instructions, setInstructions] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  // Every request names the project that owns the requirement.
  const at = (suffix = "") =>
    inProject("/requirements/" + item.requirement_id + suffix, item.project_id);
  const guard = { sequence: item.sequence, version: item.version, expected_status: item.status };
  const invalid =
    !draft.title.trim() ||
    !draft.description.trim() ||
    draft.acceptance_criteria.some((c) => !c.description.trim());
  async function run(kind: string, fn: () => Promise<void>) {
    setBusy(kind);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  }
  const setCriterion = (i: number, patch: Partial<Content["acceptance_criteria"][number]>) =>
    setDraft({
      ...draft,
      acceptance_criteria: draft.acceptance_criteria.map((x, j) => (j === i ? { ...x, ...patch } : x)),
    });
  return (
    <Drawer
      wide
      title="Rewrite requirement"
      subtitle={visibleNumber(item) + " · v" + item.version}
      onClose={onClose}
      footer={
        <>
          <span className="meta grow">
            Saving creates v{item.version + 1}, returns it to pending review and clears its
            alignment score until it is reevaluated.
          </span>
          <button type="button" className="btn" onClick={onClose} disabled={!!busy}>
            Cancel
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={invalid || !!busy}
            onClick={() =>
              void run("save", async () => {
                await api(
                  at("/revision"),
                  json({
                    ...guard,
                    content: {
                      ...draft,
                      clarification_notes: draft.clarification_notes.filter((n) => n.trim()),
                    },
                  }),
                );
                onSaved();
              })
            }
          >
            {busy === "save" && <span className="spin" aria-hidden />}
            Save Revision
          </button>
        </>
      }
    >
      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}
      <div className="rw-grid">
        <div className="rw-orig">
          <span className="rw-label">Original · v{item.version}</span>
          <b>{item.title}</b>
          <span className="chip">{item.category}</span>
          <p className="t2">{item.description}</p>
          <Criteria value={item} />
        </div>
        <fieldset className="rw-new" disabled={!!busy} style={{ border: 0, padding: 0, margin: 0 }}>
          <span className="rw-label proposed">Proposed revision</span>
          <div className="rw-ai">
            <label htmlFor="rw-instr" className="ch">
              AI rewrite instructions
            </label>
            <textarea
              id="rw-instr"
              className="textarea sm"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Describe the revision you want"
              rows={2}
            />
            <div className="row">
              <button
                type="button"
                className="btn sm"
                disabled={!instructions.trim()}
                onClick={() =>
                  void run("propose", async () =>
                    setDraft(
                      await api<Content>(at("/proposal"), json({ ...guard, instructions })),
                    ),
                  )
                }
              >
                {busy === "propose" ? <span className="spin" aria-hidden /> : <Sparkles aria-hidden />}
                Propose rewrite
              </button>
              <span className="meta">The proposal fills the fields below. Nothing is saved until you confirm.</span>
            </div>
          </div>
          <div className="field">
            <label htmlFor="rw-title">Title</label>
            <input
              id="rw-title"
              className="input"
              value={draft.title}
              onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor="rw-cat">Category</label>
            <select
              id="rw-cat"
              className="select"
              value={draft.category}
              onChange={(e) => setDraft({ ...draft, category: e.target.value })}
            >
              {categories.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="rw-desc">Description</label>
            <textarea
              id="rw-desc"
              className="textarea"
              rows={4}
              value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            />
          </div>
          <div className="field">
            <span className="ch">Acceptance criteria</span>
            <ul className="ac-edit criteria-edit">
              {draft.acceptance_criteria.map((c, i) => (
                <li key={i}>
                  <textarea
                    className="textarea"
                    aria-label={"Criterion " + (i + 1)}
                    value={c.description}
                    onChange={(e) => setCriterion(i, { description: e.target.value })}
                  />
                  <select
                    className="select"
                    aria-label={"Origin " + (i + 1)}
                    value={c.origin}
                    onChange={(e) =>
                      setCriterion(i, { origin: e.target.value as "explicit" | "suggested" })
                    }
                  >
                    <option value="explicit">Explicit</option>
                    <option value="suggested">Suggested</option>
                  </select>
                  <button
                    type="button"
                    className="iconbtn"
                    aria-label={"Remove criterion " + (i + 1)}
                    onClick={() =>
                      setDraft({
                        ...draft,
                        acceptance_criteria: draft.acceptance_criteria.filter((_, j) => i !== j),
                      })
                    }
                  >
                    <X />
                  </button>
                </li>
              ))}
            </ul>
            <button
              type="button"
              className="linkbtn ctx-new"
              onClick={() =>
                setDraft({
                  ...draft,
                  acceptance_criteria: [
                    ...draft.acceptance_criteria,
                    { description: "", origin: "suggested" },
                  ],
                })
              }
            >
              <Plus aria-hidden />
              Add criterion
            </button>
          </div>
          <div className="field">
            <label htmlFor="rw-notes">Clarification notes · one per line</label>
            <textarea
              id="rw-notes"
              className="textarea sm"
              value={draft.clarification_notes.join("\n")}
              onChange={(e) =>
                setDraft({ ...draft, clarification_notes: e.target.value.split("\n") })
              }
            />
          </div>
          {invalid && (
            <p className="meta err-text">Title, description and every criterion need text.</p>
          )}
        </fieldset>
      </div>
    </Drawer>
  );
}

/** Full requirement detail. Read-only mode hides every state-changing action. */
export function RequirementDetail({
  item,
  catalog,
  readOnly = false,
  onChanged,
  onBack,
}: {
  item: RecordItem;
  catalog: Catalog;
  readOnly?: boolean;
  onChanged?: (deleted?: boolean) => void;
  onBack?: () => void;
}) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [drawer, setDrawer] = useState<"" | "rewrite" | "history" | "delete">("");
  // Every request names the project that owns the requirement.
  const at = (suffix = "") =>
    inProject("/requirements/" + item.requirement_id + suffix, item.project_id);
  const guard = { sequence: item.sequence, version: item.version, expected_status: item.status };
  const frozen = item.status === "approved";
  async function run(kind: string, fn: () => Promise<void>) {
    setBusy(kind);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  }
  const decide = (status: "approved" | "rejected") =>
    void run(status, async () => {
      await api(at("/decision"), json({ ...guard, status }));
      onChanged?.();
    });
  const ev = item.evaluation;
  return (
    <article className="panel detail" aria-label={"Requirement " + visibleNumber(item)}>
      <div className="dt-head">
        {onBack && (
          <button type="button" className="linkbtn mobile-back" onClick={onBack}>
            <ArrowLeft aria-hidden className="ic" />
            Back to list
          </button>
        )}
        <div className="row wrap">
          <Status value={item.status} />
          <span className="meta">{visibleNumber(item)}</span>
          <span className="meta">v{item.version}</span>
          <span className="chip">{item.category}</span>
          {frozen && (
            <span className="chip">
              <LockKeyhole aria-hidden />
              Frozen
            </span>
          )}
          {item.clarification_required && (
            <span className="chip">
              <CircleHelp aria-hidden />
              Needs clarification
            </span>
          )}
        </div>
        <h2 className="dt-title">{item.title}</h2>
        <p className="meta">
          {contextNames(item, catalog).join(" › ")} · {item.session_title || "Untitled analysis"}
          {item.approved_at && <> · Approved {date(item.approved_at)}</>}
        </p>
        <div className="dt-acts">
          {!readOnly && (
            <>
              <button
                type="button"
                className="btn primary"
                disabled={!!busy || frozen}
                onClick={() => decide("approved")}
              >
                {busy === "approved" ? <span className="spin" aria-hidden /> : <Check aria-hidden />}
                Approve
              </button>
              <button
                type="button"
                className="btn"
                disabled={!!busy || frozen || item.status === "rejected"}
                onClick={() => decide("rejected")}
              >
                <X aria-hidden />
                Reject
              </button>
              {!frozen && (
                <>
                  <button
                    type="button"
                    className="btn"
                    disabled={!!busy}
                    onClick={() => setDrawer("rewrite")}
                  >
                    <Pencil aria-hidden />
                    Rewrite
                  </button>
                  <button
                    type="button"
                    className="btn"
                    disabled={!!busy}
                    onClick={() =>
                      void run("reevaluate", async () => {
                        await api(at("/reevaluation"), json(guard));
                        onChanged?.();
                      })
                    }
                  >
                    {busy === "reevaluate" ? (
                      <span className="spin" aria-hidden />
                    ) : (
                      <ScanSearch aria-hidden />
                    )}
                    Reevaluate
                  </button>
                </>
              )}
            </>
          )}
          <button
            type="button"
            className="btn"
            disabled={!!busy}
            onClick={() => setDrawer("history")}
          >
            <History aria-hidden />
            History
          </button>
          {!readOnly && (
            <>
              <span className="grow" />
              <button
                type="button"
                className="iconbtn"
                aria-label={"Delete " + visibleNumber(item)}
                title="Delete requirement"
                disabled={!!busy}
                onClick={() => setDrawer("delete")}
              >
                <Trash2 />
              </button>
            </>
          )}
        </div>
        {error && (
          <div className="mt">
            <Note tone="bad" role="alert">
              {error}
            </Note>
          </div>
        )}
      </div>
      <div className="dt-body">
        <div className="dt-main">
          <section className="dsec">
            <h3 className="dsec-h">Description</h3>
            <p className="dt-desc">{item.description}</p>
          </section>
          <section className="dsec">
            <h3 className="dsec-h">Acceptance criteria</h3>
            <Criteria value={item} />
          </section>
          {item.clarification_notes.length > 0 && (
            <section className="dsec flag-sec q">
              <h3 className="dsec-h">
                <CircleHelp aria-hidden />
                Clarification notes
              </h3>
              <ul>
                {item.clarification_notes.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            </section>
          )}
          <section className="dsec">
            <h3 className="dsec-h">
              <Quote aria-hidden />
              Source evidence
            </h3>
            <Evidence item={item} />
          </section>
        </div>
        <aside className="dt-side">
          <ScoreBox item={item} />
          <Flags
            kind="q"
            title="Clarification questions"
            icon={CircleHelp}
            values={ev?.clarification_questions ?? []}
          />
          <Flags kind="a" title="AI assumptions" icon={AlertTriangle} values={ev?.assumptions ?? []} />
          <Flags
            kind="u"
            title="Unsupported claims"
            icon={ShieldAlert}
            values={ev?.unsupported_claims ?? []}
          />
        </aside>
      </div>
      {drawer === "rewrite" && (
        <RewriteDrawer
          item={item}
          onClose={() => setDrawer("")}
          onSaved={() => {
            setDrawer("");
            onChanged?.();
          }}
        />
      )}
      {drawer === "history" && <HistoryDrawer item={item} onClose={() => setDrawer("")} />}
      {drawer === "delete" && (
        <Confirm
          title="Delete requirement?"
          confirm="Delete permanently"
          danger
          busy={busy === "delete"}
          onClose={() => setDrawer("")}
          onConfirm={() =>
            void run("delete", async () => {
              await api(at(), { method: "DELETE" });
              setDrawer("");
              onChanged?.(true);
            })
          }
        >
          {visibleNumber(item)} · {item.title} and its revision history will be permanently
          deleted. This cannot be undone.
        </Confirm>
      )}
    </article>
  );
}

function Summary({ session, rows }: { session: Session; rows: RecordItem[] }) {
  const u = session.usage;
  const stats: [string, number][] = [
    ["Total", rows.length],
    ["Pending", rows.filter((r) => r.status === "pending").length],
    ["Approved", rows.filter((r) => r.status === "approved").length],
    ["Rejected", rows.filter((r) => r.status === "rejected").length],
    ["Evaluated", rows.filter((r) => alignmentOf(r) !== null).length],
  ];
  return (
    <section className="panel summ" aria-label="Analysis summary">
      <div className="summ-main">
        <h2 className="ch">{session.session_title || "Untitled analysis"}</h2>
        <p className="t2 mt-sm">{session.summary || session.error || session.stage}</p>
      </div>
      <dl className="summ-stats">
        {stats.map(([k, n]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{n}</dd>
          </div>
        ))}
      </dl>
      <dl className="summ-meta">
        <div>
          <dt>Sources</dt>
          <dd>{session.sources?.map((s) => s.filename).join(", ") || session.source_count}</dd>
        </div>
        {u && (
          <>
            <div>
              <dt>Model</dt>
              <dd>
                {u.provider ?? "provider"} · {u.model ?? "model"}
              </dd>
            </div>
            <div>
              <dt>Tokens</dt>
              <dd>
                {u.tokens_available
                  ? `${number(u.input_tokens)} in · ${number(u.output_tokens)} out · ${number(u.total_tokens)} total tokens`
                  : "Token usage unavailable"}
              </dd>
            </div>
            <div>
              <dt>Requests</dt>
              <dd>
                {u.requests} {u.requests === 1 ? "request" : "requests"}
                {u.retries ? " · " + u.retries + " retries" : ""}
              </dd>
            </div>
            <div>
              <dt>Time</dt>
              <dd>
                {(u.analysis_seconds ?? u.inference_seconds).toFixed(1)}s processing ·{" "}
                {u.inference_seconds.toFixed(1)}s inference
              </dd>
            </div>
          </>
        )}
      </dl>
    </section>
  );
}

function Filters({
  q,
  setQ,
  cat,
  setCat,
  status,
  setStatus,
  alignment,
  setAlignment,
  order,
  setOrder,
  showStatus,
}: {
  q: string;
  setQ: (v: string) => void;
  cat: string;
  setCat: (v: string) => void;
  status: string;
  setStatus: (v: string) => void;
  alignment: string;
  setAlignment: (v: string) => void;
  order: string;
  setOrder: (v: string) => void;
  showStatus: boolean;
}) {
  return (
    <div className="filters mb">
      <label className="search">
        <Search aria-hidden className="ic" />
        <input
          aria-label="Search requirements"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search ID, title or description"
        />
      </label>
      <select
        className="select"
        aria-label="Category filter"
        value={cat}
        onChange={(e) => setCat(e.target.value)}
      >
        <option value="">All categories</option>
        {categories.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      {showStatus && (
        <select
          className="select"
          aria-label="Status filter"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">All statuses</option>
          {["pending", "approved", "rejected"].map((c) => (
            <option key={c} value={c}>
              {c[0].toUpperCase() + c.slice(1)}
            </option>
          ))}
        </select>
      )}
      <select
        className="select"
        aria-label="Alignment filter"
        value={alignment}
        onChange={(e) => setAlignment(e.target.value)}
      >
        <option value="">All alignment</option>
        {[...bands, notEvaluated].map((b) => (
          <option key={b}>{b}</option>
        ))}
      </select>
      <select
        className="select"
        aria-label="Sort requirements"
        value={order}
        onChange={(e) => setOrder(e.target.value)}
      >
        <option value="updated">Recently updated</option>
        <option value="lowest">Lowest alignment first</option>
        <option value="highest">Highest alignment first</option>
        <option value="id">Requirement ID</option>
      </select>
    </div>
  );
}

export function Review({
  approved,
  sid,
  setSid,
  context,
  onContext,
}: {
  approved: boolean;
  sid: string;
  setSid: (v: string) => void;
  context: Context;
  onContext: (c: Context) => void;
}) {
  const { catalog } = useCatalog();
  const scope = new URLSearchParams(Object.entries(context).filter(([, v]) => v)).toString();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [rows, setRows] = useState<RecordItem[]>([]);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState(false);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [status, setStatus] = useState("");
  const [alignment, setAlignment] = useState("");
  const [order, setOrder] = useState("updated");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [tick, setTick] = useState(0);
  const [removing, setRemoving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const refresh = () => setTick((t) => t + 1);

  const project = context.project_id;
  useEffect(() => {
    let live = true;
    async function load() {
      if (!project) {
        setRows([]);
        setSessions([]);
        setSession(null);
        setBusy(false);
        return;
      }
      setBusy(true);
      setError("");
      try {
        if (approved) {
          const all = await api<RecordItem[]>("/requirements?approved=true&" + scope);
          if (live) setRows(all);
          return;
        }
        const all = await api<Session[]>("/analyses?" + scope);
        if (!live) return;
        setSessions(all);
        if (!all.length) {
          setSession(null);
          setRows([]);
          if (sid) setSid("");
          return;
        }
        if (!sid) {
          const r = await api<RecordItem[]>("/requirements?" + scope);
          if (live) {
            setSession(null);
            setRows(r);
          }
          return;
        }
        const [s, r] = await Promise.all([
          api<Session>(inProject("/analyses/" + sid, project)),
          api<RecordItem[]>(
            inProject("/requirements?session_id=" + encodeURIComponent(sid), project),
          ),
        ]);
        if (live) {
          setSession(s);
          setRows(r);
        }
      } catch (e) {
        if (live) {
          setRows([]);
          setSession(null);
          setError(errorMessage(e));
        }
      } finally {
        if (live) setBusy(false);
      }
    }
    void load();
    return () => {
      live = false;
    };
  }, [approved, sid, setSid, tick, scope, project]);

  // Unevaluated records sort as -1 so the lowest-first order surfaces them for manual review.
  const rank = (r: RecordItem) => alignmentOf(r) ?? -1;
  const filtered = rows
    .filter(
      (r) =>
        (!cat || r.category === cat) &&
        (!status || r.status === status) &&
        (!alignment ||
          (alignment === notEvaluated
            ? alignmentOf(r) === null
            : alignmentLabel(r) === alignment)) &&
        [r.title, r.description, visibleNumber(r), r.session_title || ""]
          .join(" ")
          .toLowerCase()
          .includes(q.toLowerCase()),
    )
    .sort((a, b) =>
      order === "lowest"
        ? rank(a) - rank(b)
        : order === "highest"
          ? rank(b) - rank(a)
          : order === "id"
            ? visibleNumber(a).localeCompare(visibleNumber(b), undefined, { numeric: true })
            : 0,
    );
  const current = approved
    ? rows.find((r) => r.requirement_id === selected)
    : (filtered.find((r) => r.requirement_id === selected) ?? filtered[0]);
  const filtering = !!(q || cat || status || alignment);
  const running = !!session && ["queued", "processing", "failing"].includes(session.status);

  const empty = (
    <section className="panel">
      <Empty
        icon={ClipboardCheck}
        title={
          filtering
            ? "No matching requirements"
            : approved
              ? "No approved requirements yet"
              : "No requirements to review"
        }
      >
        {filtering
          ? "Adjust the search or filters."
          : approved
            ? "Approve a requirement in Review to see it here."
            : "Generate an analysis or select a completed session."}
      </Empty>
    </section>
  );

  return (
    <>
      <PageHeader
        title={approved ? "Approved Requirements" : "Review Requirements"}
        description={
          approved
            ? "Frozen requirements with their evidence, evaluation and revision history."
            : "Check each requirement against its source evidence, then approve, reject or revise it."
        }
        actions={
          <button type="button" className="btn" aria-label="Refresh requirements" onClick={refresh}>
            <RefreshCw aria-hidden />
            Refresh
          </button>
        }
      />
      <section className="panel ctx mb">
        <ContextPicker
          requireProject
          value={context}
          onChange={(v) => {
            onContext(v);
            setSid("");
            setSelected("");
          }}
        />
        {!approved && sessions.length > 0 && (
          <div className="row mt" style={{ alignItems: "flex-end" }}>
            <div className="field grow">
              <label htmlFor="analysis-picker">Analysis session</label>
              <select
                id="analysis-picker"
                className="select"
                value={sid}
                onChange={(e) => {
                  setSid(e.target.value);
                  setSelected("");
                }}
              >
                <option value="">All analyses</option>
                {sessions.map((s) => (
                  <option key={s.session_id} value={s.session_id}>
                    {s.session_title || "Untitled analysis"} · {s.source_count}{" "}
                    {s.source_count === 1 ? "source" : "sources"} ·{" "}
                    {s.status[0].toUpperCase() + s.status.slice(1)} · {shortDate(s.created_at)}
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              className="btn"
              aria-label="Delete analysis session"
              disabled={busy || !session || running}
              onClick={() => setRemoving(true)}
            >
              <Trash2 aria-hidden />
              Delete analysis
            </button>
          </div>
        )}
      </section>
      {!approved && session && !busy && <Summary session={session} rows={rows} />}
      {session?.evaluation_error && !busy && (
        <div className="mb">
          <Note tone="warn">{session.evaluation_error}</Note>
        </div>
      )}
      {!project && (
        <section className="panel">
          <Empty icon={ClipboardCheck} title="Select a project">
            {approved
              ? "Approved requirements are shown one project at a time. Choose a project above."
              : "Requirements are reviewed one project at a time. Choose a project above."}
          </Empty>
        </section>
      )}
      <div hidden={!project}>
      <Filters
        {...{ q, setQ, cat, setCat, status, setStatus, alignment, setAlignment, order, setOrder }}
        showStatus={!approved}
      />
      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}
      {busy ? (
        <Spinner label="Loading requirements…" />
      ) : approved ? (
        filtered.length ? (
          <section className="panel">
            <div className="tbl-wrap">
              <table className="tbl">
                <caption className="sr-only">Approved requirements</caption>
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>Title</th>
                    <th>Category</th>
                    <th>Project</th>
                    <th>Feature</th>
                    <th>Release</th>
                    <th className="num">Version</th>
                    <th>Alignment</th>
                    <th>Approved</th>
                    <th>State</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((r) => {
                    const [p, f, rel] = contextNames(r, catalog);
                    return (
                      <tr
                        key={r.requirement_id}
                        className="clickable"
                        onClick={() => setSelected(r.requirement_id)}
                      >
                        <td className="meta nowrap">{visibleNumber(r)}</td>
                        <td>
                          <button
                            type="button"
                            className="rowlink"
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelected(r.requirement_id);
                            }}
                          >
                            {r.title}
                          </button>
                        </td>
                        <td>{r.category}</td>
                        <td>{p}</td>
                        <td>{f}</td>
                        <td>{rel}</td>
                        <td className="num">v{r.version}</td>
                        <td>
                          <ScorePill score={alignmentOf(r)} />
                        </td>
                        <td className="nowrap">{r.approved_at ? shortDate(r.approved_at) : "—"}</td>
                        <td>
                          <span className="chip">
                            <LockKeyhole aria-hidden />
                            Frozen
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        ) : (
          empty
        )
      ) : current ? (
        <div className={"split " + (detail ? "mv-detail" : "mv-list")}>
          <section className="panel list-pane" aria-label="Requirements">
            <div className="lp-h meta">
              {filtered.length} of {rows.length} requirement{rows.length === 1 ? "" : "s"}
            </div>
            <ul className="rq-list">
              {filtered.map((r) => (
                <li key={r.requirement_id}>
                  <button
                    type="button"
                    className={"rq" + (current.requirement_id === r.requirement_id ? " on" : "")}
                    aria-current={current.requirement_id === r.requirement_id}
                    onClick={() => {
                      setSelected(r.requirement_id);
                      setDetail(true);
                    }}
                  >
                    <span className="row meta">
                      <span>
                        {visibleNumber(r)} · v{r.version}
                      </span>
                      <ScorePill score={alignmentOf(r)} />
                    </span>
                    <span className="rq-t">{r.title}</span>
                    <span className="row meta">
                      <Status value={r.status} />
                      <span>
                        {r.clarification_required && (
                          <CircleHelp aria-label="Needs clarification" className="ic" />
                        )}{" "}
                        {r.category}
                      </span>
                    </span>
                    {!sid && <span className="meta">{r.session_title || "Untitled analysis"}</span>}
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <div className="detail">
            <RequirementDetail
              key={current.requirement_id + "-" + current.version + "-" + current.status}
              item={current}
              catalog={catalog}
              onBack={() => setDetail(false)}
              onChanged={(deleted) => {
                if (deleted) {
                  setSelected("");
                  setDetail(false);
                }
                refresh();
              }}
            />
          </div>
        </div>
      ) : (
        empty
      )}
      </div>
      {approved && current && (
        <Drawer
          wide
          title={visibleNumber(current) + " · " + current.title}
          subtitle="Approved and frozen. Read-only."
          onClose={() => setSelected("")}
        >
          <RequirementDetail item={current} catalog={catalog} readOnly />
        </Drawer>
      )}
      {removing && session && (
        <Confirm
          title="Delete analysis?"
          confirm="Delete permanently"
          danger
          busy={deleting}
          onClose={() => setRemoving(false)}
          onConfirm={async () => {
            setDeleting(true);
            setError("");
            try {
              await api(inProject("/analyses/" + session.session_id, project), {
                method: "DELETE",
              });
              setRemoving(false);
              setSid("");
              setSelected("");
              setSession(null);
              refresh();
            } catch (e) {
              setError(errorMessage(e));
              setRemoving(false);
            } finally {
              setDeleting(false);
            }
          }}
        >
          {session.session_title || "Untitled analysis"} and all {rows.length} of its requirements,
          including approved ones, will be permanently deleted. This cannot be undone.
        </Confirm>
      )}
    </>
  );
}
