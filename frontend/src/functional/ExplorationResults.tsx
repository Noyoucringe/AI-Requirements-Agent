import { useState } from "react";
import { api, errorMessage, json } from "../api";
import { Note, Panel, Status } from "../ui";
import { BASE, evidenceUrl, money, tone, type Session } from "./model";

export function ExplorationResults({ session, refresh }: { session: Session; refresh: (id: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const data = session.exploration;
  if (!data) return null;
  const { counts, tests, defects, remaining, usage } = data;
  const latest = tests.at(-1);
  const confirmed = defects.filter((d) => d.status === "confirmed").length;
  const manage = async (test: string, operation: "approve" | "rerun") => {
    setBusy(true);
    setError("");
    try {
      const result = await api<{ session_id: string }>(
        BASE + "/sessions/" + session.session_id + "/tests/" + test + "/" + operation, json({}),
      );
      await refresh(result.session_id);
    } catch (e) {
      setError(errorMessage(e));
    }
    setBusy(false);
  };
  const gallery = (names: string[]) => (
    <ul className="ft-gallery">
      {names.map((name) => (
        <li key={name}>
          <a href={evidenceUrl(data.run_id, name)} target="_blank" rel="noreferrer">
            <img loading="lazy" src={evidenceUrl(data.run_id, name)} alt={"Browser observation " + name} />
          </a>
        </li>
      ))}
    </ul>
  );
  return (
    <Panel title={session.strategy === "replay" ? "Reviewed test replay" : "Autonomous AI Testing"} id="ft-exploration">
      <div className="stack-v gap-sm">
        <div className="row gap-sm" style={{ flexWrap: "wrap" }} aria-live="polite">
          <span>{data.inventory.length} features discovered · {tests.length} generated · {tests.length - counts.running} completed</span>
          <span className="chip ok">{counts.passed} passed</span>
          <span className="chip bad">{counts.failed} failed</span>
          <span className="chip warn">{counts.blocked} blocked</span>
          <span className="chip">{counts.unverified} unverified</span>
        </div>
        <b>{confirmed} confirmed · {defects.length - confirmed} suspected defects</b>
        <p className="meta">
          {data.elapsed}s elapsed · {remaining.seconds}s left · {remaining.actions} actions, {remaining.requests} requests,
          {" "}{remaining.tokens} tokens and {money(remaining.usd)} remaining
        </p>
        <p className="meta">
          {usage.attempts} model requests · {usage.total_tokens ?? "Unreported"} tokens ({usage.token_coverage}) ·
          {" "}{usage.estimated_cost_usd == null ? "Cost unavailable" : money(usage.estimated_cost_usd) + " estimated"}
        </p>
        {!session.finished && (
          <dl className="ft-now">
            <dt>Page</dt><dd>{data.page}</dd>
            {latest && <>
              <dt>Feature</dt><dd>{latest.feature}</dd>
              <dt>Objective</dt><dd>{latest.objective}</dd>
              <dt>Action</dt><dd>{latest.action} · {latest.decision}</dd>
              <dt>Expected</dt><dd>{latest.expected}</dd>
              <dt>Observed</dt><dd>{latest.actual || "Waiting for observation"}</dd>
            </>}
          </dl>
        )}
        {data.reason && <p>{data.reason}</p>}
        {session.finished && !defects.length && <p>No defects identified within the checks completed. Coverage is partial.</p>}
        {(["confirmed", "suspected"] as const).map((status) => defects.some((d) => d.status === status) && (
          <section key={status}>
            <h3 className="ch">{status === "confirmed" ? "Confirmed defects" : "Investigation candidates"}</h3>
            <ul className="ft-bugs">
              {defects.filter((d) => d.status === status).map((d) => (
                <li key={d.id}>
                  <span className="chip bad">{d.severity}</span> <b>{d.id} · {d.feature}</b>
                  <p>{d.description} · {d.role}</p>
                  <dl className="ft-now">
                    <dt>Expected</dt><dd>{d.expected}</dd>
                    <dt>Actual</dt><dd>{d.actual}</dd>
                    <dt>Reproduction</dt><dd>{d.reproduction?.actual ?? "Not verified"}</dd>
                  </dl>
                  <details>
                    <summary>Reproduction steps and evidence</summary>
                    <p>{d.preconditions}</p>
                    <ol>{d.steps.map((step, i) => <li key={i}>{step}</li>)}</ol>
                    {Object.entries(d.diagnostics).map(([key, line]) => <p key={key}>{key} · {line}</p>)}
                    <p>Cause · {d.cause} {d.lead}</p><p>{d.recommendation}</p>
                    {session.finished && gallery(d.screenshots)}
                  </details>
                </li>
              ))}
            </ul>
          </section>
        ))}
        {error && <Note tone="bad" role="alert">{error}</Note>}
        <h3 className="ch">Generated tests</h3>
        {tests.map((t) => (
          <details key={t.id}>
            <summary>{t.id} · {t.objective} <Status value={t.status} tone={tone(t.status)} /></summary>
            <p>{t.preconditions} · Build {data.version}</p>
            <dl className="ft-now">
              <dt>Action</dt><dd>{t.action}</dd>
              <dt>Assertion</dt><dd>{t.expected} · {t.source}</dd>
              <dt>Actual</dt><dd>{t.actual || "Pending"}</dd>
            </dl>
            {t.references.map((r, i) => <p className="meta" key={i}>Related · {r.requirement_id} v{r.version} · {r.ref} · {r.text}</p>)}
            {session.finished && gallery(t.screenshots)}
            {session.finished && session.strategy === "autonomous" && ["passed", "failed"].includes(t.status) && (
              <details>
                <summary>Review all actions for reuse</summary>
                <ol>{data.history.slice(0, data.history.findIndex((h) => h.test === t.id) + 1).map((h) =>
                  <li key={h.step}>{h.tool} · {h.action}</li>)}</ol>
                {session.approvals?.includes(t.id)
                  ? <button className="btn sm" disabled={busy} onClick={() => void manage(t.id, "rerun")}>Rerun approved test</button>
                  : <button className="btn sm" disabled={busy} onClick={() => void manage(t.id, "approve")}>Approve for reuse</button>}
              </details>
            )}
          </details>
        ))}
        <details>
          <summary>Discovery inventory and coverage gaps</summary>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>Page and role</th><th>Feature</th><th>Fields</th><th>Coverage</th></tr></thead>
              <tbody>{data.inventory.map((item, i) => (
                <tr key={i}>
                  <td>{item.page}</td><td>{item.feature}<div className="meta">{item.expectations.join(" ")}</div></td>
                  <td>{item.fields.join(", ")}</td><td>{item.status} · {item.reason}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </details>
      </div>
    </Panel>
  );
}
