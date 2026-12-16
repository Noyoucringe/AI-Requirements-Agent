import { ListChecks, Play, X } from "lucide-react";
import { Note, Panel } from "../ui";
import { BLOCKED_REASONS, money, type Plan } from "./model";

export function PlanPreview({ plan, busy, onRun, onDiscard }: { plan: Plan; busy: boolean; onRun: () => void; onDiscard: () => void }) {
  if (plan.blocked || !plan.scenario) {
    const blocked = plan.blocked;
    return (
      <Panel title="Blocked" icon={X} id="ft-plan">
        <div className="stack-v gap-sm">
          <Note tone="warn" role="alert">
            <b>{BLOCKED_REASONS[blocked?.reason ?? ""] ?? "Blocked"}.</b> {blocked?.message} Nothing was run.
          </Note>
          {blocked?.question && <p>{blocked.question}</p>}
          {!!blocked?.unsupported.length && (
            <div>
              <h3 className="ch">Not covered by any registered scenario</h3>
              <ul>
                {blocked.unsupported.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="row">
            <button className="btn" onClick={onDiscard}>Change the instruction</button>
          </div>
        </div>
      </Panel>
    );
  }
  const { planner } = plan;
  const used = [
    planner.model ?? "No model",
    `${planner.requests} request${planner.requests === 1 ? "" : "s"}`,
    planner.retries ? `${planner.retries} retried` : "",
    planner.tokens === null ? "" : `${planner.tokens} tokens`,
    planner.cost_usd === null ? "" : `about ${money(planner.cost_usd)}`,
  ];
  return (
    <Panel title="Plan for review" description="Nothing runs until you confirm it." icon={ListChecks} id="ft-plan">
      <div className="stack-v">
        <div>
          <p className="meta">Selected scenario</p>
          <h3 className="sh">{plan.scenario.title}</h3>
          <p className="t2">{plan.explanation}</p>
          <p>
            <b>Expected behaviour.</b> {plan.scenario.expected_behaviour}
          </p>
        </div>
        <dl className="kv">
          <dt>Instruction</dt>
          <dd>{plan.instruction || "None: you chose the scenario."}</dd>
          <dt>Project</dt>
          <dd>{plan.project_name ?? "Whole organization"}</dd>
          <dt>Environment</dt>
          <dd>
            <b>{plan.environment.title}.</b> {plan.limits.environment}
          </dd>
          <dt>Time limit</dt>
          <dd>{Math.ceil(plan.limits.run_timeout_seconds / 60)} min</dd>
          <dt>Planning used</dt>
          <dd>{planner.requests ? used.filter(Boolean).join(" · ") : "No model"}. The run itself calls no live model.</dd>
        </dl>
        <div className="tbl-wrap">
          <table className="tbl">
            <caption className="sr-only">Acceptance criteria this run verifies</caption>
            <thead>
              <tr>
                <th>Criterion</th>
                <th>Verified by this run</th>
              </tr>
            </thead>
            <tbody>
              {plan.criteria.map((c) => (
                <tr key={c.criterion_id}>
                  <td className="nowrap">
                    {c.criterion_id} {c.requested && <span className="chip info">Asked for</span>}
                  </td>
                  <td>{c.text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <details>
          <summary>Steps it will carry out ({plan.scenario.steps.length})</summary>
          <ol>
            {plan.scenario.steps.map((s) => (
              <li key={s.step_id}>{s.title}</li>
            ))}
          </ol>
        </details>
        {!!plan.reference_criteria.length && (
          <div>
            <h3 className="ch">Related criteria in this project’s approved requirements</h3>
            <p className="meta">For comparison only. This run does not verify them.</p>
            <ul>
              {plan.reference_criteria.map((r) => (
                <li key={r.requirement_id + r.ref}>
                  <b>
                    {r.requirement_id} v{r.version} {r.ref}
                  </b>{" "}
                  — {r.text}
                </li>
              ))}
            </ul>
          </div>
        )}
        {plan.status !== "ready" && (
          <Note tone="warn">{plan.status === "expired" ? "This plan has expired. Generate it again." : "This plan has already been run."}</Note>
        )}
        <div className="row gap-sm">
          <button className="btn primary" disabled={busy || plan.status !== "ready"} onClick={onRun}>
            <Play aria-hidden /> Start test
          </button>
          <button className="btn" disabled={busy} onClick={onDiscard}>Discard plan</button>
        </div>
      </div>
    </Panel>
  );
}
