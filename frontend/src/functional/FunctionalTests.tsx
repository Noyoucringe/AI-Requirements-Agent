import { useCallback, useEffect, useState } from "react";
import { Check, FileText, History, ListChecks, Play, Square, X } from "lucide-react";
import { api, date, errorMessage, json } from "../api";
import type { AccessMe } from "../access/model";
import { Empty, Note, PageHeader, Panel, Spinner, Status } from "../ui";

type StepDef = { step_id: string; title: string; actor: string };
type Blocked = { reason: string; message: string; question: string; unsupported: string[] };
export type Plan = {
  plan_id: string;
  project_name: string | null;
  instruction: string;
  status: "ready" | "blocked" | "used" | "expired";
  blocked: Blocked | null;
  scenario: { title: string; expected_behaviour: string; steps: StepDef[] } | null;
  criteria: { criterion_id: string; text: string; requested: boolean }[];
  reference_criteria: { requirement_id: string; version: number; title: string; ref: string; text: string }[];
  explanation: string;
  limits: { run_timeout_seconds: number; environment: string };
  planner: { model: string | null; requests: number; tokens: number };
};
type RunRow = {
  run_id: string;
  project_id: string | null;
  scenario: string;
  status: string;
  summary: string;
  requested_by: { name: string };
  requested_at: string;
};
export type Run = RunRow & {
  title: string;
  planned_steps: StepDef[];
  steps: { seq: number; step_id: string; status: string; observations?: string[]; screenshots?: string[]; error?: string; duration_ms?: number }[];
  checks: { check: string; passed: boolean; detail: string }[];
  criteria: { criterion_id: string; text: string; verdict: "passed" | "failed" | "not_verified" }[];
  evidence: { name: string; bytes: number }[];
  can_stop: boolean;
  stop_requested_by: { name: string } | null;
};

const BASE = "/functional-tests";
const POLL_MS = 1500;
const BLOCKED: Record<string, string> = {
  unsupported: "Not supported",
  ambiguous: "Ambiguous",
  not_permitted: "Not permitted",
  invalid_instruction: "Invalid instruction",
  no_scenario_available: "No scenario can run",
  invalid_response: "Unusable model answer",
  budget_exhausted: "Planning budget reached",
  planner_unavailable: "Planning model unavailable",
  timed_out: "Planning timed out",
};
const VERDICT = { passed: ["ok", "Passed"], failed: ["bad", "Failed"], not_verified: ["neu", "Not verified"] } as const;

const active = (status: string) => status === "queued" || status === "running";
const tone = (status: string) =>
  status === "passed" ? "ok" : status === "failed" || status === "error" ? "bad" : status === "interrupted" ? "warn" : "info";
const evidenceUrl = (run: string, name: string) => `/api${BASE}/runs/${run}/evidence/${encodeURIComponent(name)}`;

/** Where the person may run tests: the whole organization, or projects their role covers. */
function scopes(me: AccessMe) {
  const projects = me.capabilities.projects
    .filter((p) => p.permissions.includes("functional_tests.run"))
    .map((p) => ({ id: p.project_id, name: p.name }));
  return me.capabilities.organization.includes("functional_tests.run")
    ? [{ id: "", name: "Whole organization (no project)" }, ...projects]
    : projects;
}

function PlanPreview({ plan, busy, onStart, onDiscard }: { plan: Plan; busy: boolean; onStart: () => void; onDiscard: () => void }) {
  if (plan.blocked || !plan.scenario) {
    const blocked = plan.blocked;
    return (
      <Panel title="Blocked" icon={X} id="ft-plan">
        <div className="stack-v gap-sm">
          <Note tone="warn" role="alert">
            <b>{BLOCKED[blocked?.reason ?? ""] ?? "Blocked"}.</b> {blocked?.message} Nothing was run.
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
  const minutes = Math.ceil(plan.limits.run_timeout_seconds / 60);
  return (
    <Panel title="Plan for review" description="Nothing runs until you start it." icon={ListChecks} id="ft-plan">
      <div className="stack-v">
        <div>
          <h3 className="sh">{plan.scenario.title}</h3>
          <p className="t2">{plan.explanation}</p>
          <p>
            <b>Expected behaviour.</b> {plan.scenario.expected_behaviour}
          </p>
        </div>
        <dl className="kv">
          <dt>Instruction</dt>
          <dd>{plan.instruction}</dd>
          <dt>Scope</dt>
          <dd>{plan.project_name ?? "Whole organization"}</dd>
          <dt>Runs against</dt>
          <dd>{plan.limits.environment}</dd>
          <dt>Time limit</dt>
          <dd>{minutes} min</dd>
          <dt>Planning used</dt>
          <dd>
            {plan.planner.model ?? "No model"} · {plan.planner.requests} request{plan.planner.requests === 1 ? "" : "s"}. The run itself calls no model.
          </dd>
        </dl>
        <div>
          <h3 className="ch">Steps ({plan.scenario.steps.length})</h3>
          <ol>
            {plan.scenario.steps.map((s) => (
              <li key={s.step_id}>{s.title}</li>
            ))}
          </ol>
        </div>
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
          <Note tone="warn">{plan.status === "expired" ? "This plan has expired. Create it again." : "This plan has already been run."}</Note>
        )}
        <div className="row gap-sm">
          <button className="btn primary" disabled={busy || plan.status !== "ready"} onClick={onStart}>
            <Play aria-hidden /> Start run
          </button>
          <button className="btn" disabled={busy} onClick={onDiscard}>Discard plan</button>
        </div>
      </div>
    </Panel>
  );
}

function Steps({ run }: { run: Run }) {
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
              {def.title} <span className="sr-only">{status.replace("_", " ")}</span>
              {status === "stopped" && <span className="meta"> · stopped before it finished</span>}
              {step?.error && <div className="meta">{step.error}</div>}
              {!!step?.observations?.length && <div className="meta">{step.observations.join(" ")}</div>}
              {!!step?.screenshots?.length && (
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

/** Screenshots are only served once the run has finished, so they are withheld until then. */
function withoutPictures(run: Run): Run {
  return { ...run, steps: run.steps.map((s) => ({ ...s, screenshots: [] })) };
}

function Report({ run, onStop, stopping }: { run: Run; onStop: () => void; stopping: boolean }) {
  const running = active(run.status);
  const done = run.steps.filter((s) => s.status === "passed" || s.status === "failed").length;
  const total = run.planned_steps.length;
  return (
    <Panel
      title={run.title}
      description={`Requested by ${run.requested_by.name} on ${date(run.requested_at)}`}
      icon={FileText}
      id="ft-run"
      actions={
        <>
          <Status value={run.status} tone={tone(run.status)} />
          {run.can_stop && (
            <button className="btn danger sm" disabled={stopping} onClick={onStop}>
              <Square aria-hidden /> {stopping ? "Stopping…" : "Stop run"}
            </button>
          )}
        </>
      }
    >
      <div className="stack-v">
        <div role="status">
          <div
            className={"bar " + (running ? "" : run.status === "passed" ? "ok" : "bad")}
            role="progressbar"
            aria-label="Steps completed"
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={done}
          >
            <i style={{ width: `${total ? (done / total) * 100 : 0}%` }} />
          </div>
          <p className="meta">
            {done} of {total} steps{running ? (run.status === "queued" ? " · waiting to start" : "") : ""}
            {run.summary && ` · ${run.summary}`}
          </p>
        </div>
        <Steps run={running ? withoutPictures(run) : run} />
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
        {!running && !!run.evidence.length && (
          <div>
            <h3 className="ch">Evidence files</h3>
            <ul>
              {run.evidence
                .filter((f) => !f.name.endsWith(".png"))
                .map((f) => (
                  <li key={f.name}>
                    <a href={evidenceUrl(run.run_id, f.name)} target="_blank" rel="noreferrer">
                      {f.name}
                    </a>
                  </li>
                ))}
            </ul>
          </div>
        )}
      </div>
    </Panel>
  );
}

export function FunctionalTests({ me }: { me: AccessMe }) {
  const options = scopes(me);
  const [scope, setScope] = useState(options[0]?.id ?? "");
  const [instruction, setInstruction] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [rows, setRows] = useState<RunRow[] | null>(null);
  const [busy, setBusy] = useState<"" | "plan" | "start" | "stop">("");
  const [error, setError] = useState("");

  const fail = useCallback((e: unknown) => setError(errorMessage(e)), []);
  const open = useCallback((id: string) => api<Run>(`${BASE}/runs/${id}`).then(setRun).catch(fail), [fail]);
  const loadRows = useCallback(
    () =>
      api<RunRow[]>(`${BASE}/runs`)
        .then((found) => {
          setRows(found);
          return found;
        })
        .catch((e) => {
          fail(e);
          return [];
        }),
    [fail],
  );

  // A run in progress is picked up again after a reload or a visit to another page.
  useEffect(() => {
    void loadRows().then((found) => {
      const current = found.find((r) => active(r.status));
      if (current) void open(current.run_id);
    });
  }, [loadRows, open]);

  // Progress: ask again while the shown run is unfinished.
  useEffect(() => {
    if (!run || !active(run.status)) return;
    const timer = setTimeout(() => {
      api<Run>(`${BASE}/runs/${run.run_id}`)
        .then((next) => {
          setRun(next);
          if (!active(next.status)) void loadRows();
        })
        .catch((e) => {
          fail(e);
          setRun({ ...run }); // keep asking: one failed request is not the end of the run
        });
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [run, loadRows, fail]);

  const act = async (kind: "plan" | "start" | "stop", work: () => Promise<void>) => {
    setBusy(kind);
    setError("");
    try {
      await work();
    } catch (e) {
      fail(e);
    } finally {
      setBusy("");
    }
  };
  const makePlan = () =>
    act("plan", async () => {
      setPlan(null);
      setPlan(await api<Plan>(`${BASE}/plans`, json({ instruction: instruction.trim(), ...(scope ? { project_id: scope } : {}) })));
    });
  const start = () =>
    act("start", async () => {
      const queued = await api<{ run_id: string }>(`${BASE}/plans/${plan!.plan_id}/run`, json({}));
      setPlan(null);
      await open(queued.run_id);
      await loadRows();
    });
  const stop = () =>
    act("stop", async () => {
      await api(`${BASE}/runs/${run!.run_id}/stop`, json({}));
      await open(run!.run_id);
      await loadRows();
    });

  const projectName = (id: string | null) =>
    id ? (me.capabilities.projects.find((p) => p.project_id === id)?.name ?? id) : "Whole organization";

  return (
    <>
      <PageHeader
        title="Functional tests"
        description="Describe what to test, review the plan, then run it against a throwaway copy of the application."
      />
      {error && (
        <Note tone="bad" role="alert">
          {error}
        </Note>
      )}
      <div className="stack-v">
        {options.length === 0 ? (
          <Empty title="No project to test in">Ask an administrator to assign you to a project.</Empty>
        ) : (
          <Panel title="New test" id="ft-new">
            <div className="stack-v gap-sm">
              <div className="field" style={{ maxWidth: 360 }}>
                <label htmlFor="ft-scope">Project</label>
                <select
                  id="ft-scope"
                  className="select"
                  value={scope}
                  onChange={(e) => {
                    setScope(e.target.value);
                    setPlan(null);
                  }}
                >
                  {options.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="ft-instruction">What should be tested?</label>
                <textarea
                  id="ft-instruction"
                  className="textarea"
                  style={{ minHeight: 90 }}
                  maxLength={2000}
                  placeholder="For example: check that a new colleague has no access until a role is assigned."
                  value={instruction}
                  onChange={(e) => setInstruction(e.target.value)}
                />
              </div>
              <div className="row gap-sm">
                <button className="btn primary" disabled={!!busy || !instruction.trim()} onClick={() => void makePlan()}>
                  Create plan
                </button>
                {busy === "plan" && <Spinner label="Planning" />}
              </div>
            </div>
          </Panel>
        )}
        {plan && <PlanPreview plan={plan} busy={!!busy} onStart={() => void start()} onDiscard={() => setPlan(null)} />}
        {run && <Report run={run} stopping={busy === "stop" || (active(run.status) && !!run.stop_requested_by)} onStop={() => void stop()} />}
        <Panel title="Runs" icon={History} bodyClass="panel-b flush">
          {rows === null ? (
            <Spinner label="Loading runs" />
          ) : rows.length === 0 ? (
            <Empty title="No runs yet">A run appears here once a plan is started.</Empty>
          ) : (
            <div className="tbl-wrap">
              <table className="tbl">
                <caption className="sr-only">Previous functional test runs</caption>
                <thead>
                  <tr>
                    <th>Requested</th>
                    <th>Scope</th>
                    <th>By</th>
                    <th>Status</th>
                    <th>Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.run_id} className={run?.run_id === r.run_id ? "sel" : undefined}>
                      <td className="nowrap">
                        <button className="rowlink" onClick={() => void open(r.run_id)}>
                          {date(r.requested_at)}
                        </button>
                      </td>
                      <td>{projectName(r.project_id)}</td>
                      <td>{r.requested_by.name}</td>
                      <td>
                        <Status value={r.status} tone={tone(r.status)} />
                      </td>
                      <td>{r.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      </div>
    </>
  );
}
