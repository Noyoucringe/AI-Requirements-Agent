import { useEffect, useState } from "react";
import { History as HistoryIcon, RefreshCw, Search, Trash2 } from "lucide-react";
import {
  costAndContext,
  api,
  date,
  duration,
  errorMessage,
  number,
  shortDate,
  tokenCoverage,
  type Session,
  type UsageTotals,
} from "./api";
import { ContextPicker, contextNames, useCatalog, type Context } from "./Projects";
import { inProject } from "./scope";
import { Confirm, Drawer, Empty, Note, PageHeader, Spinner, Status } from "./ui";

const RUNNING = ["queued", "processing", "failing"];
const current = (s: Session) => (s.evaluated_count ?? 0) + (s.unevaluated_count ?? 0);

function Tokens({ usage }: { usage?: UsageTotals }) {
  const coverage = tokenCoverage(usage);
  if (!usage || coverage === "unavailable") return <span className="meta">Unavailable</span>;
  return (
    <span>
      {number(usage.total_tokens)}
      {coverage === "partial" && (
        <span className="meta" title="Some provider responses did not report token usage">
          {" "}
          · partial
        </span>
      )}
    </span>
  );
}

function Detail({
  sid,
  project,
  onClose,
  onReview,
}: {
  sid: string;
  project: string;
  onClose: () => void;
  onReview: () => void;
}) {
  const { catalog } = useCatalog();
  const [item, setItem] = useState<Session | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Session>(inProject("/analyses/" + sid, project))
      .then(setItem)
      .catch((e) => setError(errorMessage(e)));
  }, [sid, project]);
  const u = item?.usage;
  return (
    <Drawer
      wide
      title={item?.session_title || "Analysis"}
      subtitle={item ? contextNames(item, catalog).join(" › ") : undefined}
      onClose={onClose}
      footer={
        item?.status === "completed" && (
          <button type="button" className="btn primary" onClick={onReview}>
            Review requirements
          </button>
        )
      }
    >
      {error && (
        <Note tone="bad" role="alert">
          {error}
        </Note>
      )}
      {!item && !error && <Spinner label="Loading analysis…" />}
      {item && (
        <div className="stack-v">
          <dl className="kv">
            <dt>Status</dt>
            <dd>
              <Status value={item.status} /> <span className="meta">{item.stage}</span>
            </dd>
            <dt>Created</dt>
            <dd>{date(item.created_at)}</dd>
            {item.updated_at && (
              <>
                <dt>Last updated</dt>
                <dd>{date(item.updated_at)}</dd>
              </>
            )}
            <dt>Requirements</dt>
            <dd>
              {current(item)} now · {item.count} generated originally
            </dd>
            <dt>Alignment evaluated</dt>
            <dd>
              {item.evaluated_count ?? 0} of {current(item)} current requirements
            </dd>
          </dl>
          {item.error && <Note tone="bad">{item.error}</Note>}
          {item.evaluation_error && <Note tone="warn">{item.evaluation_error}</Note>}
          {item.summary && (
            <section>
              <h3 className="ch mb">Consolidated summary</h3>
              <p className="t2">{item.summary}</p>
            </section>
          )}
          <section>
            <h3 className="ch mb">Sources</h3>
            <div className="tbl-wrap">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>Type</th>
                    <th className="num">Size</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {(item.sources ?? []).map((s) => (
                    <tr key={s.source_id}>
                      <td>{s.filename}</td>
                      <td>{s.source_type}</td>
                      <td className="num">{(s.size / 1048576).toFixed(2)} MB</td>
                      <td>
                        <Status value={s.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section>
            <h3 className="ch mb">Inference usage</h3>
            {u ? (
              <dl className="kv">
                <dt>Provider and model</dt>
                <dd>
                  {u.provider ?? item.provider ?? "—"} · {u.model ?? item.model ?? "—"}
                </dd>
                <dt>Tokens</dt>
                <dd>
                  {tokenCoverage(u) === "unavailable"
                    ? "Not reported by the provider"
                    : `${number(u.input_tokens)} in · ${number(u.output_tokens)} out · ${number(u.total_tokens)} total`}
                  {tokenCoverage(u) === "partial" &&
                    " (partial: some responses did not report usage)"}
                </dd>
                <dt>Requests</dt>
                <dd>
                  {u.requests} request{u.requests === 1 ? "" : "s"}
                  {u.retries ? ` · ${u.retries} retries` : ""}
                </dd>
                <dt>Cost and context</dt>
                <dd>{costAndContext(u)}</dd>
                <dt>Duration</dt>
                <dd>
                  {duration(u.analysis_seconds ?? null)} processing ·{" "}
                  {duration(u.inference_seconds)} inference
                </dd>
                {u.stages && Object.keys(u.stages).length > 0 && (
                  <>
                    <dt>Requests by stage</dt>
                    <dd>
                      {Object.entries(u.stages)
                        .map(([k, n]) => `${k.replaceAll("_", " ")} ${n}`)
                        .join(" · ")}
                    </dd>
                  </>
                )}
                {u.failures && Object.keys(u.failures).length > 0 && (
                  <>
                    <dt>Failed requests</dt>
                    <dd>
                      {Object.entries(u.failures)
                        .map(([k, n]) => `${k.replaceAll("_", " ")} ${n}`)
                        .join(" · ")}
                    </dd>
                  </>
                )}
              </dl>
            ) : (
              <p className="meta">No usage was recorded for this analysis.</p>
            )}
          </section>
        </div>
      )}
    </Drawer>
  );
}

export function History({
  context,
  onContext,
  onReview,
}: {
  context: Context;
  onContext: (c: Context) => void;
  onReview: (id: string) => void;
}) {
  const { catalog } = useCatalog();
  const project = context.project_id;
  const [rows, setRows] = useState<Session[] | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [tick, setTick] = useState(0);
  const [open, setOpen] = useState("");
  const [removing, setRemoving] = useState<Session | null>(null);
  const [deleting, setDeleting] = useState(false);
  const scope = new URLSearchParams(Object.entries(context).filter(([, v]) => v)).toString();
  const anyRunning = !!rows?.some((r) => RUNNING.includes(r.status));
  useEffect(() => {
    let live = true;
    if (!project) {
      setRows([]);
      return;
    }
    api<Session[]>("/analyses?" + scope)
      .then((r) => {
        if (live) {
          setRows(r);
          setError("");
        }
      })
      .catch((e) => {
        if (live) setError(errorMessage(e));
      });
    return () => {
      live = false;
    };
  }, [scope, tick, project]);
  useEffect(() => {
    if (!anyRunning) return;
    const t = setTimeout(() => setTick((n) => n + 1), 3000);
    return () => clearTimeout(t);
  }, [anyRunning, rows]);

  const filtered = (rows ?? []).filter(
    (r) =>
      (!status || (status === "running" ? RUNNING.includes(r.status) : r.status === status)) &&
      (r.session_title || "Untitled analysis").toLowerCase().includes(q.toLowerCase()),
  );

  return (
    <>
      <PageHeader
        title="Analysis History"
        description="Every analysis run, with its sources, outcome and inference usage. Requirement counts reflect records that exist now; usage reflects the original run."
        actions={
          <button type="button" className="btn" onClick={() => setTick((n) => n + 1)}>
            <RefreshCw aria-hidden />
            Refresh
          </button>
        }
      />
      <section className="panel ctx mb">
        <ContextPicker requireProject value={context} onChange={onContext} />
      </section>
      <div className="filters mb">
        <label className="search">
          <Search aria-hidden className="ic" />
          <input
            aria-label="Search analyses"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search analyses"
          />
        </label>
        <select
          className="select"
          aria-label="Status filter"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">All statuses</option>
          <option value="completed">Completed</option>
          <option value="running">In progress</option>
          <option value="failed">Failed</option>
        </select>
      </div>
      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}
      {!project ? (
        <section className="panel">
          <Empty icon={HistoryIcon} title="Select a project">
            Analysis history is shown one project at a time. Choose a project above.
          </Empty>
        </section>
      ) : rows === null ? (
        !error && <Spinner label="Loading analyses…" />
      ) : filtered.length === 0 ? (
        <section className="panel">
          <Empty icon={HistoryIcon} title={rows.length ? "No matching analyses" : "No analyses yet"}>
            {rows.length
              ? "Adjust the search or filters."
              : "Analyses appear here after you generate requirements."}
          </Empty>
        </section>
      ) : (
        <section className="panel">
          <div className="tbl-wrap">
            <table className="tbl">
              <caption className="sr-only">Analysis history</caption>
              <thead>
                <tr>
                  <th>Analysis</th>
                  <th className="num">Sources</th>
                  <th>Status</th>
                  <th className="num">Requirements</th>
                  <th>Evaluated</th>
                  <th>Provider · Model</th>
                  <th className="num">Tokens</th>
                  <th className="num">Duration</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((r) => {
                  const running = RUNNING.includes(r.status);
                  const now = current(r);
                  return (
                    <tr key={r.session_id}>
                      <td>
                        <button type="button" className="rowlink" onClick={() => setOpen(r.session_id)}>
                          {r.session_title || "Untitled analysis"}
                        </button>
                        <span className="meta">
                          {shortDate(r.created_at)} · {contextNames(r, catalog).join(" › ")}
                        </span>
                      </td>
                      <td className="num">{r.source_count}</td>
                      <td>
                        <Status value={r.status} />
                      </td>
                      <td className="num">
                        {r.status === "completed" ? (
                          <>
                            {now}
                            {now !== r.count && (
                              <span className="meta" title="Generated originally">
                                of {r.count} generated
                              </span>
                            )}
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>
                        {r.status === "completed" && now
                          ? `${r.evaluated_count ?? 0} of ${now}`
                          : "—"}
                      </td>
                      <td className="meta">
                        {r.usage?.provider ?? r.provider ?? "—"} · {r.usage?.model ?? r.model ?? "—"}
                      </td>
                      <td className="num">
                        <Tokens usage={r.usage} />
                      </td>
                      <td className="num">{duration(r.usage?.analysis_seconds ?? null)}</td>
                      <td>
                        <div className="row" style={{ justifyContent: "flex-end", flexWrap: "nowrap" }}>
                          <button
                            type="button"
                            className="btn sm"
                            aria-label={"Open " + (r.session_title || "analysis")}
                            onClick={() => setOpen(r.session_id)}
                          >
                            Open
                          </button>
                          {r.status === "completed" && (
                            <button
                              type="button"
                              className="btn sm"
                              onClick={() => onReview(r.session_id)}
                            >
                              Review
                            </button>
                          )}
                          <button
                            type="button"
                            className="iconbtn"
                            aria-label={"Delete " + (r.session_title || "analysis")}
                            disabled={running}
                            title={running ? "Wait for processing to finish" : "Delete analysis"}
                            onClick={() => setRemoving(r)}
                          >
                            <Trash2 />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {open && (
        <Detail
          sid={open}
          project={project}
          onClose={() => setOpen("")}
          onReview={() => {
            const id = open;
            setOpen("");
            onReview(id);
          }}
        />
      )}
      {removing && (
        <Confirm
          title="Delete analysis?"
          confirm="Delete permanently"
          danger
          busy={deleting}
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            setDeleting(true);
            try {
              await api(inProject("/analyses/" + removing.session_id, project), { method: "DELETE" });
              setTick((n) => n + 1);
            } catch (e) {
              setError(errorMessage(e));
            } finally {
              setDeleting(false);
              setRemoving(null);
            }
          }}
        >
          {removing.session_title || "Untitled analysis"}, its sources and all {current(removing)}{" "}
          of its requirements, including approved ones, will be permanently deleted. This cannot be
          undone.
        </Confirm>
      )}
    </>
  );
}
