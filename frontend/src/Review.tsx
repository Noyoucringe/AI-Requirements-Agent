import {ContextPicker,ContextName,emptyContext,useCatalog} from "./Projects";
import { useEffect, useState } from "react";
import {
  BookOpen,
  Check,
  Gauge,
  ClipboardCheck,
  FileText,
  History,
  ListFilter,
  LockKeyhole,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  ScanSearch,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import {
  alignmentLabel,
  alignmentOf,
  alignmentTone,
  api,
  bands,
  categories,
  date,
  errorMessage,
  evaluationState,
  json,
  notEvaluated,
  type Content,
  type EventItem,
  type RecordItem,
  visibleNumber,
  type Session,
} from "./api";

function content(r: RecordItem): Content {
  return {
    title: r.title,
    category: r.category,
    description: r.description,
    acceptance_criteria: r.acceptance_criteria,
    clarification_notes: r.clarification_notes,
  };
}
function Body({ value }: { value: Content }) {
  return (
    <>
      <p>{value.description}</p>
      <h4>Acceptance criteria</h4>
      {value.acceptance_criteria.length ? (
        <ul>
          {value.acceptance_criteria.map((c, i) => (
            <li key={i}>
              {c.description} <small className="tag">{c.origin}</small>
            </li>
          ))}
        </ul>
      ) : (
        <p>None recorded.</p>
      )}
      {value.clarification_notes.length > 0 && (
        <>
          <h4>Needs clarification</h4>
          <ul>
            {value.clarification_notes.map((n, i) => (
              <li key={i}>{n}</li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}
function Score({ item, compact = false }: { item: RecordItem; compact?: boolean }) {
  const score = alignmentOf(item);
  return (
    <span
      className={"alignment " + alignmentTone(score)}
      title="Heuristic Context Alignment Score"
    >
      <b>{score === null ? "--" : score}</b>
      {!compact && <span>{alignmentLabel(item)}</span>}
    </span>
  );
}
function List({ title, values }: { title: string; values: string[] }) {
  if (!values.length) return null;
  return (
    <>
      <h4>{title}</h4>
      <ul>
        {values.map((v, i) => (
          <li key={i}>{v}</li>
        ))}
      </ul>
    </>
  );
}
function Alignment({
  item,
  busy,
  onReevaluate,
}: {
  item: RecordItem;
  busy: boolean;
  onReevaluate: (() => void) | null;
}) {
  const ev = item.evaluation;
  const score = alignmentOf(item);
  return (
    <section className="subsection evaluation">
      <div className="panel-title">
        <Gauge />
        <h3>Context alignment</h3>
        <Score item={item} />
      </div>
      <div className="meta">
        <span>Status · {evaluationState(item)}</span>
        {ev && <span>Content v{ev.content_version}</span>}
        {ev?.evaluator_model && <span>{ev.evaluator_model}</span>}
        {ev?.evaluated_at && <span>{date(ev.evaluated_at)}</span>}
      </div>
      {score === null ? (
        <p>
          <strong>{notEvaluated}.</strong>{" "}
          {ev?.error ??
            ev?.alignment_reason ??
            "No evaluation has been recorded for this content version."}
        </p>
      ) : (
        <>
          <p>{ev?.alignment_reason}</p>
          {ev?.components && (
            <div className="counts">
              {Object.entries(ev.components).map(([k, n]) => (
                <span key={k}>
                  <b>{n}</b> {k.replaceAll("_", " ")}
                </span>
              ))}
            </div>
          )}
          <List title="Score limits applied" values={ev?.score_caps ?? []} />
        </>
      )}
      <List title="AI assumptions" values={ev?.assumptions ?? []} />
      <List title="Unsupported claims" values={ev?.unsupported_claims ?? []} />
      <List
        title="Clarification questions"
        values={ev?.clarification_questions ?? []}
      />
      <p className="muted">
        The Context Alignment Score is a heuristic review aid, not a calibrated
        probability of correctness. It never approves a requirement. Confirm every
        requirement against its source evidence.
      </p>
      {onReevaluate && (
        <button disabled={busy} onClick={onReevaluate}>
          <ScanSearch />
          Reevaluate
        </button>
      )}
    </section>
  );
}
function Detail({ item, refresh }: { item: RecordItem; refresh: () => void }) {
  const {catalog}=useCatalog();
  const [draft, setDraft] = useState<Content | null>(null);
  const [instructions, setInstructions] = useState("");
  const [history, setHistory] = useState<EventItem[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const base = "/requirements/" + item.requirement_id;
  const guard = {
    sequence: item.sequence,
    version: item.version,
    expected_status: item.status,
  };
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  function decide(status: "approved" | "rejected") {
    void run(async () => {
      await api(base + "/decision", json({ ...guard, status }));
      refresh();
    });
  }
  return (
    <article className="panel detail">
      <div className="meta">
        <span className={"tag " + item.status}>{item.status}</span>
        <span>{visibleNumber(item)}</span>
        <span>v{item.version}</span>
        {item.status === "approved" && <span><LockKeyhole size={14}/>Frozen</span>}
      </div>
      <h2>{item.title}</h2>
      <span className="tag">{item.category}</span>
      <ContextName value={item} catalog={catalog}/>
      <Body value={item} />
      <h4>Source evidence</h4>
      {item.sources.length === 0 && <p>No verified quotations.</p>}
      {item.sources.map((s, i) => (
        <blockquote key={i}>
          {s.original_text}
          <footer>
            {s.filename} ·{" "}
            {Object.entries(s.reference)
              .filter(([k]) => k !== "offset")
              .map(([k, v]) => k.replaceAll("_", " ") + " " + v)
              .join(" · ")}
            <br />
            {s.segment_id}
          </footer>
        </blockquote>
      ))}
      <Alignment
        item={item}
        busy={busy}
        onReevaluate={
          item.status === "approved"
            ? null
            : () =>
                void run(async () => {
                  await api(base + "/reevaluation", json(guard));
                  refresh();
                })
        }
      />
      <small className="session-id">Analysis · {item.session_title || "Untitled analysis"}</small>
      {item.approved_at && <p>Approved {date(item.approved_at)}</p>}
      <div className="actions">
        <button
          disabled={busy || !!draft || item.status === "approved"}
          onClick={() => decide("approved")}
        >
          <Check />
          Approve
        </button>
        <button
          disabled={busy || !!draft || item.status === "rejected" || item.status === "approved"}
          onClick={() => decide("rejected")}
        >
          <X />
          Reject
        </button>
        {item.status !== "approved" && <button
          disabled={busy || !!draft}
          onClick={() => setDraft(structuredClone(content(item)))}
        >
          <Pencil />
          Rewrite
        </button>}
        <button
          disabled={busy}
          onClick={() =>
            void run(async () =>
              setHistory(
                history ? null : await api<EventItem[]>(base + "/history"),
              ),
            )
          }
        >
          <History />
          History
        </button>
      </div>
      {history && (
        <div className="subsection">
          <h3>Revision history</h3>
          {history.map((e) => (
            <details key={e.sequence}>
              <summary>
                v{e.version} · {e.action} · {date(e.at)}
              </summary>
              {e.content ? (
                <>
                  <strong>{e.content.title}</strong>
                  <Body value={e.content} />
                </>
              ) : (
                <p>Review status changed to {e.action}.</p>
              )}
            </details>
          ))}
        </div>
      )}
      {draft && item.status !== "approved" && (
        <fieldset disabled={busy} className="subsection">
          <legend>Proposed revision</legend>
          <details open>
            <summary>Original content · v{item.version}</summary>
            <strong>{item.title}</strong>
            <p>{item.category}</p>
            <Body value={item} />
          </details>
          <label>
            AI rewrite instructions
            <textarea
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Describe the revision you want"
              rows={2}
            />
          </label>
          <button
            disabled={!instructions.trim()}
            onClick={() =>
              void run(async () =>
                setDraft(
                  await api<Content>(
                    base + "/proposal",
                    json({ ...guard, instructions }),
                  ),
                ),
              )
            }
          >
            <Sparkles />
            Propose rewrite
          </button>
          <label>
            Proposed title
            <input
              value={draft.title}
              onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            />
          </label>
          <label>
            Proposed category
            <select
              value={draft.category}
              onChange={(e) => setDraft({ ...draft, category: e.target.value })}
            >
              {categories.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          <label>
            Proposed description
            <textarea
              rows={3}
              value={draft.description}
              onChange={(e) =>
                setDraft({ ...draft, description: e.target.value })
              }
            />
          </label>
          <h4>Proposed acceptance criteria</h4>
          {draft.acceptance_criteria.map((c, i) => (
            <div className="criterion" key={i}>
              <textarea
                aria-label={"Criterion " + (i + 1)}
                value={c.description}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    acceptance_criteria: draft.acceptance_criteria.map(
                      (x, j) =>
                        j === i ? { ...x, description: e.target.value } : x,
                    ),
                  })
                }
              />
              <select
                aria-label={"Origin " + (i + 1)}
                value={c.origin}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    acceptance_criteria: draft.acceptance_criteria.map(
                      (x, j) =>
                        j === i
                          ? {
                              ...x,
                              origin: e.target.value as
                                | "explicit"
                                | "suggested",
                            }
                          : x,
                    ),
                  })
                }
              >
                <option>explicit</option>
                <option>suggested</option>
              </select>
              <button
                className="icon"
                aria-label="Remove criterion"
                onClick={() =>
                  setDraft({
                    ...draft,
                    acceptance_criteria: draft.acceptance_criteria.filter(
                      (_, j) => i !== j,
                    ),
                  })
                }
              >
                <X />
              </button>
            </div>
          ))}
          <button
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
            <Plus />
            Add criterion
          </button>
          <label>
            Clarification notes · one per line
            <textarea
              value={draft.clarification_notes.join("\n")}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  clarification_notes: e.target.value.split("\n"),
                })
              }
            />
          </label>
          <div className="actions">
            <button
              className="primary"
              disabled={
                !draft.title.trim() ||
                !draft.description.trim() ||
                draft.acceptance_criteria.some((c) => !c.description.trim())
              }
              onClick={() =>
                void run(async () => {
                  await api(
                    base + "/revision",
                    json({
                      ...guard,
                      content: {
                        ...draft,
                        clarification_notes: draft.clarification_notes.filter(
                          (n) => n.trim(),
                        ),
                      },
                    }),
                  );
                  setDraft(null);
                  refresh();
                })
              }
            >
              Confirm revision
            </button>
            <button onClick={() => setDraft(null)}>Cancel</button>
          </div>
        </fieldset>
      )}
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
    </article>
  );
}
export function Review({
  approved,
  sid,
  setSid,
}: {
  approved: boolean;
  sid: string;
  setSid: (v: string) => void;
}) {
  const [context,setContext]=useState(emptyContext);
  const scope=new URLSearchParams(Object.entries(context).filter(([,v])=>v)).toString();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [rows, setRows] = useState<RecordItem[]>([]);
  const [selected, setSelected] = useState("");
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [status, setStatus] = useState("");
  const [alignment, setAlignment] = useState("");
  const [order, setOrder] = useState("updated");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const [deleting,setDeleting]=useState(false);
  async function remove(path:string,label:string,isSession=false){
    if(!window.confirm('Permanently delete '+label+'?'))return;
    setDeleting(true);setError('');
    try{
      await api(path,{method:'DELETE'});
      setSelected('');
      if(isSession){setSid('');setSession(null);setRows([]);}
      setTick(t=>t+1);
    }catch(e){setError(errorMessage(e));}finally{setDeleting(false);}
  }
  useEffect(() => {
    let live = true;
    async function load() {
      setBusy(true);
      setError("");
      try {
        if (approved) {
          const all = await api<RecordItem[]>("/requirements?approved=true&"+scope);
          if (live) setRows(all);
          return;
        }
        const all = await api<Session[]>("/analyses?"+scope);
        if (!live) return;
        setSessions(all);
        if(!all.length){setSession(null);setRows([]);setSid("");return;}
        if(!sid){
          const r=await api<RecordItem[]>("/requirements?"+scope);
          if(live){setSession(null);setRows(r);}
        }
        if (sid) {
          const [s, r] = await Promise.all([
            api<Session>("/analyses/" + sid),
            api<RecordItem[]>(
              "/requirements?session_id=" + encodeURIComponent(sid),
            ),
          ]);
          if (live) {
            setSession(s);
            setRows(r);
          }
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
  }, [approved, sid, setSid, tick, scope]);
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
            ? visibleNumber(a).localeCompare(visibleNumber(b))
            : 0,
    );
  const current =
    filtered.find((r) => r.requirement_id === selected) ?? filtered[0];
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>{approved ? "Approved requirements" : "Review requirements"}</h1>
          <p>
            {approved
              ? "Browse approved records and their revision histories."
              : "Check each requirement against its source evidence."}
          </p>
        </div>
        <button
          className="icon"
          aria-label="Refresh requirements"
          onClick={() => setTick((t) => t + 1)}
        >
          <RefreshCw />
        </button>
      </div>
      <ContextPicker value={context} onChange={v=>{setContext(v);setSid("");setSelected("");}}/>
      {!approved && sessions.length > 0 && (
        <div className="session-controls"><label className="analysis-picker">
          Analysis session
          <select
            value={sid}
            onChange={(e) => {
              setSid(e.target.value);
              setSelected("");
            }}
          >
            <option value="">All analyses</option>
            {sessions.map((s) => (
              <option key={s.session_id} value={s.session_id}>
                {s.session_title || "Untitled analysis"} · {s.source_count} {s.source_count === 1 ? "source" : "sources"} · {s.status[0].toUpperCase() + s.status.slice(1)} · {new Date(s.created_at).toLocaleDateString("en-US",{month:"short", day:"numeric",year:"numeric"})}
              </option>
            ))}
          </select>
        </label><button className="icon" aria-label="Delete analysis session" disabled={busy||deleting||!session||['queued','processing','failing'].includes(session.status)} onClick={()=>void remove('/analyses/'+sid,session?.session_title||'Untitled analysis',true)}><Trash2/></button></div>
      )}
      {!approved && session && !busy && (
        <section className="panel summary">
          <div className="panel-title">
            <BookOpen />
            <h2>Consolidated summary</h2>
          </div>
          <p>{session.summary || session.error || session.stage}</p>
          <div className="meta">
            {session.sources?.map((s) => (
              <span key={s.source_id}>
                <FileText size={14} />
                {s.filename} · {s.status}
              </span>
            ))}
          </div>
          <div className="counts">
            {["total", "pending", "approved", "rejected"].map((k) => (
              <span key={k}>
                <b>
                  {k === "total"
                    ? rows.length
                    : rows.filter((r) => r.status === k).length}
                </b>{" "}
                {k}
              </span>
            ))}
            <span>
              <b>{rows.filter((r) => alignmentOf(r) !== null).length}</b> evaluated
            </span>
            <span>
              <b>{rows.filter((r) => alignmentOf(r) === null).length}</b> unevaluated
            </span>
          </div>
          {session.usage && (
            <div className="meta usage">
              <span>
                {session.usage.provider ?? "provider"} ·{" "}
                {session.usage.model ?? "model"}
              </span>
              <span>
                {session.usage.tokens_available
                  ? session.usage.input_tokens +
                    " in · " +
                    session.usage.output_tokens +
                    " out · " +
                    session.usage.total_tokens +
                    " total tokens"
                  : "Token usage unavailable"}
              </span>
              <span>
                {session.usage.requests}{" "}
                {session.usage.requests === 1 ? "request" : "requests"}
                {session.usage.retries ? " · " + session.usage.retries + " retries" : ""}
              </span>
              <span>
                {(session.usage.analysis_seconds ?? session.usage.inference_seconds).toFixed(
                  1,
                )}
                s processing · {session.usage.inference_seconds.toFixed(1)}s inference
              </span>
            </div>
          )}
        </section>
      )}
      <div className="filters">
        <label className="search">
          <Search />
          <input
            aria-label="Search requirements"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search requirements"
          />
        </label>
        <label className="filter">
          <ListFilter />
          <select
            aria-label="Category filter"
            value={cat}
            onChange={(e) => setCat(e.target.value)}
          >
            <option value="">All categories</option>
            {categories.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        {!approved && (
          <select
            aria-label="Status filter"
            value={status}
            onChange={(e) => setStatus(e.target.value)}
          >
            <option value="">All statuses</option>
            {["pending", "approved", "rejected"].map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        )}
        <select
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
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
      {busy ? (
        <p role="status">Loading requirements…</p>
      ) : current ? (
        <div className="review-layout">
          <div className="panel record-list">
            {filtered.map((r) => (
              <div className="requirement-card" key={r.requirement_id}><button
                key={r.requirement_id}
                className={
                  current.requirement_id === r.requirement_id ? "active" : ""
                }
                onClick={() => setSelected(r.requirement_id)}
              >
                <small>
                  {visibleNumber(r)} · {r.status}{(approved || !sid) && " · " + (r.session_title || "Untitled analysis")}
                </small>
                <strong>{r.title}</strong>
                <span>{r.category}</span>
                <span className="card-score">
                  <Score item={r} />
                </span>
              </button><button className="icon delete-record" aria-label={'Delete '+visibleNumber(r)+' '+r.title} disabled={deleting} onClick={()=>void remove('/requirements/'+r.requirement_id,visibleNumber(r)+' '+r.title)}><Trash2/></button></div>
            ))}
          </div>
          <Detail
            key={
              current.requirement_id +
              "-" +
              current.version +
              "-" +
              current.status
            }
            item={current}
            refresh={() => setTick((t) => t + 1)}
          />
        </div>
      ) : (
        <div className="panel empty-queue">
          <ClipboardCheck />
          <strong>
            {q || cat || status || alignment
              ? "No matching requirements"
              : approved
                ? "No approved requirements yet"
                : "No requirements to review"}
          </strong>
          <p>
            {q || cat || status || alignment
              ? "Adjust the search or filters."
              : approved
                ? "Approve a requirement in Review to see it here."
                : "Generate an analysis or select a completed session."}
          </p>
        </div>
      )}
    </>
  );
}
