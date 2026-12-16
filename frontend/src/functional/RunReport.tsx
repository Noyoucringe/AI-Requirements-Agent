import { useState } from "react";
import { Check, FileText, Square, X } from "lucide-react";
import { date } from "../api";
import { Note, Panel, Status } from "../ui";
import { active, DECISION, evidenceUrl, reportUrl, tone, VERDICT, type Review, type Run } from "./model";

const size = (bytes: number) => (bytes >= 1_048_576 ? `${(bytes / 1_048_576).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`);

function Steps({ run }: { run: Run }) {
  // Screenshots are only served once the run has finished.
  const finished = !active(run.status);
  const reported = new Map(run.steps.map((s) => [s.step_id, s]));
  return (
    <ol className="stages" aria-label="Steps">
      {run.planned_steps.map((def, index) => {
        const step = reported.get(def.step_id);
        const status = step?.status ?? "pending";
        const look = status === "passed" ? "done" : status === "failed" ? "failed" : status === "running" ? "active" : "";
        return (
          <li key={def.step_id} className={"stage " + look}>
            <span className="stage-ic" aria-hidden>
              {status === "passed" ? <Check /> : status === "failed" ? <X /> : status === "running" ? <span className="spin" /> : index + 1}
            </span>
            <div className="stage-t grow" style={{ overflowWrap: "anywhere" }}>
              {def.title} <span className="sr-only">{status}</span>
              {status === "stopped" && <span className="meta"> · stopped before it finished</span>}
              {step?.error && <div className="meta">{step.error}</div>}
              {!!step?.observations?.length && <div className="meta">{step.observations.join(" ")}</div>}
              {finished && !run.evidence_removed_at && !!step?.screenshots?.length && (
                <div className="row gap-sm" style={{ flexWrap: "wrap", marginTop: 6 }}>
                  {step.screenshots.map((name) => (
                    <a key={name} href={evidenceUrl(run.run_id, name)} target="_blank" rel="noreferrer">
                      <img
                        src={evidenceUrl(run.run_id, name)}
                        alt={`Screenshot: ${def.title}`}
                        loading="lazy"
                        style={{ width: 160, height: 100, objectFit: "cover", objectPosition: "top", border: "1px solid var(--border)", borderRadius: 6 }}
                      />
                    </a>
                  ))}
                </div>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function Evidence({ run }: { run: Run }) {
  const traces = run.evidence.filter((f) => f.name.endsWith(".zip"));
  const files = run.evidence.filter((f) => !f.name.endsWith(".zip") && !f.name.endsWith(".png"));
  if (run.evidence_removed_at)
    return <p className="meta">The screenshots, traces and logs of this run were removed under the retention limit.</p>;
  const pictures = run.evidence.filter((f) => f.name.endsWith(".png"));
  return (
    <>
      {!!pictures.length && (
        <div>
          <h3 className="ch">Evidence gallery</h3>
          <ul className="ft-gallery">
            {pictures.map((f) => (
              <li key={f.name}>
                <a href={evidenceUrl(run.run_id, f.name)} target="_blank" rel="noreferrer">
                  <img src={evidenceUrl(run.run_id, f.name)} alt="" loading="lazy" />
                  <span className="meta">{f.name}</span>
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}
      {!!traces.length && (
        <div>
          <h3 className="ch">Traces</h3>
          <p className="meta">
            Every action, page snapshot and network request, one file per participant, with credentials removed. Download, then run{" "}
            <code>npx playwright show-trace</code> with the file from the <code>frontend</code> folder.
          </p>
          <ul>
            {traces.map((f) => (
              <li key={f.name}>
                <a href={evidenceUrl(run.run_id, f.name)} download={f.name}>
                  {f.name}
                </a>{" "}
                <span className="meta">{size(f.bytes)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {!!files.length && (
        <div>
          <h3 className="ch">Logs and summary</h3>
          <ul>
            {files.map((f) => (
              <li key={f.name}>
                <a href={evidenceUrl(run.run_id, f.name)} target="_blank" rel="noreferrer">
                  {f.name}
                </a>{" "}
                <span className="meta">{size(f.bytes)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

function Reviews({ run, busy, onReview }: { run: Run; busy: boolean; onReview: (decision: Review["decision"], comment: string) => void }) {
  const [decision, setDecision] = useState<Review["decision"]>("accepted");
  const [comment, setComment] = useState("");
  if (!run.reviews.length && !run.can_review) return null;
  return (
    <div>
      <h3 className="ch">Review</h3>
      {run.reviews.map((review, index) => (
        <p key={index}>
          <Status value={DECISION[review.decision][1]} tone={DECISION[review.decision][0]} />{" "}
          <span className="meta">
            {review.name} · {date(review.at)}
          </span>
          {review.comment && <span className="t2"> — {review.comment}</span>}
        </p>
      ))}
      {run.can_review && (
        <div className="stack-v gap-sm">
          <div className="field" style={{ maxWidth: 260 }}>
            <label htmlFor="ft-decision">Decision</label>
            <select id="ft-decision" className="select" value={decision} onChange={(e) => setDecision(e.target.value as Review["decision"])}>
              <option value="accepted">Accept the result</option>
              <option value="needs_attention">Needs attention</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="ft-comment">Comment{decision === "accepted" ? " (optional)" : ""}</label>
            <textarea id="ft-comment" className="textarea" maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)} />
          </div>
          <div className="row">
            <button
              className="btn"
              disabled={busy || (decision === "needs_attention" && !comment.trim())}
              onClick={() => {
                onReview(decision, comment.trim());
                setComment("");
              }}
            >
              Record review
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function RunReport({
  run,
  busy,
  stopping,
  onStop,
  onReview,
}: {
  run: Run;
  busy: boolean;
  stopping: boolean;
  onStop: () => void;
  onReview: (decision: Review["decision"], comment: string) => void;
}) {
  const running = active(run.status);
  const done = run.steps.filter((s) => s.status === "passed" || s.status === "failed").length;
  const total = run.planned_steps.length;
  const bar = running ? "" : run.status === "passed" ? "ok" : run.status === "failed" ? "bad" : "warn";
  return (
    <Panel
      title={run.title}
      description={`Requested by ${run.requested_by.name} on ${date(run.requested_at)}`}
      icon={FileText}
      id="ft-run"
      actions={
        <>
          <Status value={run.status} tone={tone(run.status)} />
          {!running && (
            <a className="btn sm" href={reportUrl(run.run_id)} download>
              Download PDF report
            </a>
          )}
          {run.can_stop && (
            <button className="btn danger sm" disabled={stopping} onClick={onStop}>
              <Square aria-hidden /> {stopping ? "Stopping…" : "Stop test"}
            </button>
          )}
        </>
      }
    >
      <div className="stack-v">
        {run.instruction && (
          <p className="t2">
            <b>Instruction.</b> {run.instruction}
          </p>
        )}
        <div role="status">
          <div
            className={"bar " + bar}
            role="progressbar"
            aria-label="Steps completed"
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={done}
          >
            <i style={{ width: `${total ? (done / total) * 100 : 0}%` }} />
          </div>
          <p className="meta">
            {done} of {total} steps{running ? (run.status === "queued" ? " · waiting to start" : " · running") : ""}
          </p>
        </div>
        {run.summary && <Note tone={run.status === "failed" ? "bad" : run.status === "passed" ? undefined : "warn"}>{run.summary}</Note>}
        <Steps run={run} />
        {!running && !!run.criteria.length && (
          <div className="tbl-wrap">
            <table className="tbl">
              <caption className="sr-only">Acceptance criteria results</caption>
              <thead>
                <tr>
                  <th>Criterion</th>
                  <th>Expected</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {run.criteria.map((c) => (
                  <tr key={c.criterion_id}>
                    <td className="nowrap">{c.criterion_id}</td>
                    <td>{c.text}</td>
                    <td>
                      <Status value={VERDICT[c.verdict][1]} tone={VERDICT[c.verdict][0]} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!running && !!run.checks.length && (
          <details>
            <summary>
              Database checks: {run.checks.filter((c) => c.passed).length} of {run.checks.length} passed
            </summary>
            <ul>
              {run.checks.map((c) => (
                <li key={c.check}>
                  <Status value={c.passed ? "Passed" : "Failed"} tone={c.passed ? "ok" : "bad"} /> {c.check}
                  {!c.passed && <span className="meta"> · {c.detail}</span>}
                </li>
              ))}
            </ul>
          </details>
        )}
        {!running && <Evidence run={run} />}
        {!running && <Reviews key={run.run_id} run={run} busy={busy} onReview={onReview} />}
      </div>
    </Panel>
  );
}
