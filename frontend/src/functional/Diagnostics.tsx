import { useEffect, useState } from "react";
import { api, errorMessage, json } from "../api";
import { Note, Panel } from "../ui";
import { active, BASE, type Diagnostic, type Diagnostics as Found, type Run } from "./model";

const POLL_MS = 1500;
const TABS = [
  ["network", "Network"],
  ["console", "Console"],
  ["elements", "Elements"],
  ["analysis", "Failure analysis"],
] as const;
type Tab = (typeof TABS)[number][0];

const LOOK = {
  unexpected: ["bad", "Unexpected"],
  expected: ["neu", "Expected"],
  warning: ["warn", "Warning"],
  ok: ["ok", "OK"],
} as const;

const Class = ({ event }: { event: Diagnostic }) => (
  <span className={"chip " + LOOK[event.class][0]} title={event.why || undefined}>
    {LOOK[event.class][1]}
  </span>
);

/** What the browser's developer tools showed during a run, tied to the step it happened in. */
export function Diagnostics({ run }: { run: Run }) {
  const [found, setFound] = useState<Found | null>(null);
  const [tab, setTab] = useState<Tab>("network");
  const [error, setError] = useState("");
  const [notable, setNotable] = useState(false);
  const [asking, setAsking] = useState(false);
  const [answered, setAnswered] = useState<Found["analysis"]>(null);
  const running = active(run.status);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    const ask = async () => {
      try {
        const next = await api<Found>(`${BASE}/runs/${run.run_id}/diagnostics`);
        if (stopped) return;
        setFound(next);
        setError("");
      } catch (e) {
        if (stopped) return;
        setError(errorMessage(e));
      }
      if (running) timer = setTimeout(() => void ask(), POLL_MS);
    };
    void ask();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [run.run_id, running]);

  const investigate = async () => {
    setAsking(true);
    setError("");
    try {
      setAnswered(await api<NonNullable<Found["analysis"]>>(`${BASE}/runs/${run.run_id}/analysis`, json({})));
    } catch (e) {
      setError(errorMessage(e));
    }
    setAsking(false);
  };

  const step = (event: Diagnostic) => run.planned_steps.find((s) => s.step_id === event.step_id)?.title ?? "Between steps";
  // While the run lasts the newest comes first, so it is in view; afterwards, the order things happened.
  const rows = (events: Diagnostic[]) => {
    const kept = notable ? events.filter((e) => e.class === "unexpected" || e.class === "warning" || e.slow) : events;
    return running ? [...kept].reverse() : kept;
  };
  const unexpected = (events: Diagnostic[] | undefined) => events?.filter((e) => e.class === "unexpected").length ?? 0;
  const analysis = answered ?? found?.analysis;
  const screens = found?.elements ?? [];

  if (run.evidence_removed_at)
    return (
      <Panel title="Diagnostics" id="ft-diagnostics">
        <p className="meta">The diagnostics of this run were removed with its evidence, under the retention limit.</p>
      </Panel>
    );

  return (
    <Panel title="Diagnostics" description="From the browser's developer tools. Only synthetic data appears here." id="ft-diagnostics">
      <div className="stack-v gap-sm">
        {error && (
          <Note tone="warn" role="alert">
            {error}
          </Note>
        )}
        <div className="tabs" role="tablist" aria-label="Diagnostics">
          {TABS.map(([key, label]) => (
            <button key={key} role="tab" id={`ft-tab-${key}`} aria-selected={tab === key} aria-controls="ft-tabpanel" className={"tab" + (tab === key ? " on" : "")} onClick={() => setTab(key)}>
              {label}
              {(key === "network" || key === "console") && !!unexpected(found?.[key]) && <span className="chip bad">{unexpected(found?.[key])}</span>}
            </button>
          ))}
        </div>
        <div role="tabpanel" id="ft-tabpanel" aria-labelledby={`ft-tab-${tab}`} className="ft-diag">
          {(tab === "network" || tab === "console") && (
            <label className="meta">
              <input type="checkbox" checked={notable} onChange={(e) => setNotable(e.target.checked)} /> Only problems and slow requests
            </label>
          )}
          {tab === "network" &&
            (rows(found?.network ?? []).length ? (
              <table className="tbl">
                <caption className="sr-only">Network requests</caption>
                <thead>
                  <tr>
                    <th>Request</th>
                    <th>Status</th>
                    <th>Time</th>
                  </tr>
                </thead>
                <tbody>
                  {rows(found?.network ?? []).map((e) => (
                    <tr key={e.seq}>
                      <td>
                        {e.method} {e.path}
                        <div className="meta">
                          {e.actor.replaceAll("_", " ")} · {step(e)}
                          {e.detail && ` · ${e.detail}`}
                        </div>
                      </td>
                      <td className="nowrap">
                        {e.error ?? e.status} <Class event={e} />
                      </td>
                      <td className="nowrap">
                        {e.duration_ms} ms {e.slow && <span className="chip warn">Slow</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="meta">{found?.network.length ? "No problems recorded." : "No requests recorded."}</p>
            ))}
          {tab === "console" &&
            (rows(found?.console ?? []).length ? (
              <ul>
                {rows(found?.console ?? []).map((e) => (
                  <li key={e.seq}>
                    <Class event={e} /> {e.kind === "exception" && <b>Uncaught: </b>}
                    <span style={{ whiteSpace: "pre-wrap" }}>{e.message}</span>
                    <div className="meta">
                      {e.actor.replaceAll("_", " ")} · {step(e)}
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="meta">No console errors, warnings or exceptions recorded.</p>
            ))}
          {tab === "elements" &&
            (screens.length ? (
              [...screens].reverse().map((e, index) => (
                <details key={e.seq} open={index === 0}>
                  <summary>
                    {step(e)} · {e.actor.replaceAll("_", " ")} · {e.path}
                  </summary>
                  <dl className="ft-now">
                    <dt>Headings</dt>
                    <dd>{e.headings?.join(" · ") || "–"}</dd>
                    <dt>Messages</dt>
                    <dd>{e.messages?.join(" · ") || "–"}</dd>
                    <dt>Dialogs</dt>
                    <dd>{e.dialogs?.join(" · ") || "–"}</dd>
                    <dt>Buttons</dt>
                    <dd>{e.buttons?.map((b) => b.name + (b.disabled ? " (disabled)" : "")).join(" · ") || "–"}</dd>
                    <dt>Fields</dt>
                    <dd>{e.fields?.map((f) => `${f.label || f.type}${f.invalid ? " (invalid)" : f.filled ? " (filled)" : " (empty)"}`).join(" · ") || "–"}</dd>
                    <dt>Table rows</dt>
                    <dd>{e.rows}</dd>
                  </dl>
                </details>
              ))
            ) : (
              <p className="meta">The screen is outlined after each step.</p>
            ))}
          {tab === "analysis" &&
            (running ? (
              <p className="meta">Available when the run has finished.</p>
            ) : (
              <>
                <h3 className="ch">Suspected causes, not established</h3>
                {!found?.findings.length && !analysis?.hypotheses.length && <p className="meta">The recorded evidence points to no particular cause.</p>}
                <ul>
                  {found?.findings.map((f) => (
                    <li key={f.cause}>
                      {f.cause} <span className="meta">Observed, by rule. {f.evidence.join(", ")}</span>
                    </li>
                  ))}
                  {analysis?.hypotheses.map((h) => (
                    <li key={h.cause}>
                      {h.cause}{" "}
                      <span className="meta">
                        Suspected by {analysis.model ?? "a model"}, unverified, {h.confidence} confidence. {h.evidence.join(", ")}
                        {h.next_check && ` To confirm: ${h.next_check}`}
                      </span>
                    </li>
                  ))}
                </ul>
                {analysis?.unavailable && <Note tone="warn">No result from the model: {analysis.unavailable}</Note>}
                {analysis && !analysis.unavailable && !!analysis.dropped && (
                  <p className="meta">{analysis.dropped} suggestion(s) without supporting evidence were discarded.</p>
                )}
                {found?.can_analyze && (!analysis || !!analysis.unavailable) && (
                  <div className="row gap-sm">
                    <button className="btn" disabled={asking} onClick={() => void investigate()}>
                      {asking ? "Investigating…" : "Investigate with the model"}
                    </button>
                    <span className="meta">Sends this run's synthetic evidence to the configured model, within the planning budget.</span>
                  </div>
                )}
              </>
            ))}
        </div>
      </div>
    </Panel>
  );
}
