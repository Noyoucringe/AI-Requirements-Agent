import { useState } from "react";
import { api, errorMessage, json } from "../api";
import { Note, Panel, Status } from "../ui";
import { DefectReview } from "./DefectReview";
import { BASE, evidenceUrl, money, tone, type Session } from "./model";

/** A filled field or an opened page is a step taken, not a check that passed. */
const outcome = (t: { status: string; kind?: string }) => {
  if (t.kind === "input") return t.status === "passed" ? "entered" : t.status;
  if (t.kind === "navigation") return t.status === "passed" || t.status === "unverified" ? "visited" : t.status;
  return t.status;
};

export function ExplorationResults({ session, refresh }: { session: Session; refresh: (id: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const data = session.exploration;
  if (!data) return null;
  const { counts, tests, defects, remaining, usage } = data;
  // A smoke run carries out cases a person approved: nothing is discovered or generated, and no model is asked.
  const smoke = session.strategy === "smoke";
  const latest = tests.at(-1);
  const confirmed = defects.filter((d) => d.status === "confirmed").length;
  const untested = data.inventory.filter((item) => item.status === "untested").length;
  const openPages = (data.pages ?? []).filter((page) => page.open > 0).length;
  const errors = data.errors ?? [];
  const OUTCOME = { met: "shown after the action", unmet: "not shown after the action",
    uninformative: "already shown before the action" };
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
    <Panel title={smoke ? "Smoke suite results" : session.strategy === "replay" ? "Reviewed test replay" : "Autonomous AI Testing"} id="ft-exploration">
      <div className="stack-v gap-sm">
        <div className="row gap-sm" style={{ flexWrap: "wrap" }} aria-live="polite">
          {smoke
            ? <span>{data.smoke?.name ?? "Smoke suite"} · {tests.filter((t) => t.status !== "running").length} of {data.smoke?.cases ?? tests.length} cases run</span>
            : <span>{data.inventory.length} features discovered · {tests.length} generated · {tests.filter((t) => t.status !== "running").length} completed</span>}
          <span className="chip ok">{counts.passed} passed</span>
          <span className="chip bad">{counts.failed} failed</span>
          <span className="chip warn">{counts.blocked} blocked</span>
          <span className="chip">{counts.unverified} unverified</span>
        </div>
        <b>{confirmed} confirmed · {defects.length - confirmed} suspected defects</b>
        {session.finished && (session.strategy === "autonomous" || smoke) && defects.length > 0 && (
          <DefectReview sessionId={session.session_id} canPublish />
        )}
        {smoke ? (
          <p className="meta">{data.elapsed}s elapsed · {remaining.seconds}s left · no model was used, so nothing was spent</p>
        ) : (
          <>
            <p className="meta">
              {data.elapsed}s elapsed · {remaining.seconds}s left · {remaining.actions} actions, {remaining.requests} requests,
              {" "}{remaining.tokens} tokens and {money(remaining.usd)} remaining
            </p>
            <p className="meta">
              {usage.attempts} model requests · {usage.total_tokens ?? "Unreported"} tokens ({usage.token_coverage}) ·
              {" "}{usage.estimated_cost_usd == null ? "Cost unavailable" : money(usage.estimated_cost_usd) + " estimated"}
            </p>
          </>
        )}
        {smoke && (data.healed ?? []).length > 0 && (
          <Note tone="info" role="status">
            A control was found by a close match, for this run only. The approved steps were not changed:
            {" "}{(data.healed ?? []).map((h) => `${h.step} used “${h.used}”`).join("; ")}.
          </Note>
        )}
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
        {session.finished && !defects.length && (smoke
          ? <p>{counts.unverified + counts.blocked > 0
            ? `No case failed, but ${counts.unverified + counts.blocked} could not be verified. A person has to look at those.`
            : "Every case that ran passed."}</p>
          : <p>No defects identified within the checks completed. Coverage is partial.</p>)}
        {session.finished && !smoke && (
          <p className="meta">
            {untested} of {data.inventory.length} discovered features were not tested
            {openPages > 0 && `, and ${openPages} ${openPages === 1 ? "page" : "pages"} still had untried actions`}.
          </p>
        )}
        {(["confirmed", "suspected"] as const).map((status) => defects.some((d) => d.status === status) && (
          <section key={status}>
            <h3 className="ch">{status === "confirmed" ? "Confirmed defects" : smoke ? "Failed cases" : "Investigation candidates"}</h3>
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
                  {d.rule === "requirement" && (
                    <p className="meta">The model chose which quoted criterion applies. Confirm that reading first.</p>
                  )}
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
        <h3 className="ch">{smoke ? "Cases" : "Generated tests"}</h3>
        {tests.map((t) => (
          <details key={t.id}>
            <summary>{t.id} · {t.objective} <Status value={outcome(t)} tone={outcome(t) === t.status ? tone(t.status) : "neu"} /></summary>
            <p>{t.preconditions} · Build {data.version}</p>
            <dl className="ft-now">
              <dt>Action</dt><dd>{t.action}</dd>
              <dt>Assertion</dt><dd>{t.expected} · {t.source}</dd>
              <dt>Actual</dt><dd>{t.actual || "Pending"}</dd>
            </dl>
            {t.expectation && (
              <p className="meta">
                Criterion {t.expectation.requirement_id} v{t.expectation.version} {t.expectation.ref}: “{t.expectation.quote}”
                {" "}was {OUTCOME[t.expectation.result]}.
              </p>
            )}
            {t.references.map((r, i) => <p className="meta" key={i}>Related · {r.requirement_id} v{r.version} · {r.ref} · {r.text}</p>)}
            {session.finished && gallery(t.screenshots)}
            {/* A failure from the first page load has no recorded action to replay. */}
            {session.finished && session.strategy === "autonomous" && ["passed", "failed"].includes(t.status)
              && data.history.some((h) => h.test === t.id) && (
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
        {errors.length > 0 && (
          <details>
            <summary>
              Errors observed: {errors.filter((e) => !e.expected).length} unexpected,
              {" "}{errors.filter((e) => e.expected).length} expected
            </summary>
            <ul>{errors.map((e, i) => <li key={i}>{e.test} · {e.text}{e.expected && " (expected)"}</li>)}</ul>
            <p className="meta">An error message is evidence to look at, not a defect by itself.</p>
          </details>
        )}
        {!smoke && <details>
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
        </details>}
      </div>
    </Panel>
  );
}
