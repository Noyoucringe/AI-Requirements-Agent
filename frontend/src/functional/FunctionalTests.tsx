import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, json } from "../api";
import type { AccessMe } from "../access/model";
import { Empty, Note, PageHeader, Panel, Spinner } from "../ui";
import { active, BASE, holds, money, scopes, type Config, type HistoryEntry, type Plan, type Report, type Review, type Run, type Scenario } from "./model";
import { Diagnostics } from "./Diagnostics";
import { LivePreview } from "./LivePreview";
import { PlanPreview } from "./PlanPreview";
import { QualityReport } from "./QualityReport";
import { RunHistory } from "./RunHistory";
import { RunReport } from "./RunReport";

export type { HistoryEntry, Plan, Report, Run } from "./model";

const POLL_MS = 1500;
const ISOLATED = "isolated";

export function FunctionalTests({ me }: { me: AccessMe }) {
  // What is shown follows what the person holds; the server checks every request again.
  const options = scopes(me);
  const canRead = holds(me, "functional_tests.read");
  const canRun = holds(me, "functional_tests.run");
  const canReport = canRead || holds(me, "functional_tests.report");
  const [scope, setScope] = useState(options[0]?.id ?? "");
  const [environment, setEnvironment] = useState(ISOLATED);
  const [instruction, setInstruction] = useState("");
  const [selected, setSelected] = useState(""); // a registered scenario; empty means the planner chooses
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [mode, setMode] = useState("live");
  const [config, setConfig] = useState<Config | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState<"" | "plan" | "start" | "stop" | "review">("");
  const [error, setError] = useState("");

  const fail = useCallback((e: unknown) => setError(errorMessage(e)), []);
  const open = useCallback((id: string) => api<Run>(`${BASE}/runs/${id}`).then(setRun).catch(fail), [fail]);
  const loadConfig = useCallback(() => (canRun ? api<Config>(`${BASE}/config`).then(setConfig).catch(fail) : undefined), [canRun, fail]);
  const refresh = useCallback(async () => {
    const found = canRead
      ? await api<HistoryEntry[]>(`${BASE}/history`).catch((e) => {
          fail(e);
          return [];
        })
      : [];
    setEntries(found);
    if (canReport) await api<Report>(`${BASE}/report`).then(setReport).catch(fail);
    return found;
  }, [canRead, canReport, fail]);

  // A run in progress is picked up again after a reload or a visit to another page.
  useEffect(() => {
    void loadConfig();
    if (canRun) void api<Scenario[]>(`${BASE}/scenarios`).then(setScenarios).catch(() => setScenarios([]));
    void refresh().then((found) => {
      const current = found.find((e) => e.kind === "run" && active(e.status));
      if (current) void open(current.id);
    });
  }, [canRun, loadConfig, refresh, open]);

  // Progress: ask again while the shown run is unfinished.
  useEffect(() => {
    if (!run || !active(run.status)) return;
    const timer = setTimeout(() => {
      api<Run>(`${BASE}/runs/${run.run_id}`)
        .then((next) => {
          setRun(next);
          if (!active(next.status)) void refresh();
        })
        .catch((e) => {
          fail(e);
          setRun({ ...run }); // keep asking: one failed request is not the end of the run
        });
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [run, refresh, fail]);

  const act = async (kind: Exclude<typeof busy, "">, work: () => Promise<void>) => {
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
  const generate = () =>
    act("plan", async () => {
      setPlan(null);
      setPlan(
        await api<Plan>(
          `${BASE}/plans`,
          json({
            ...(selected ? { scenario_id: selected } : { instruction: instruction.trim() }),
            environment_id: environment,
            ...(scope ? { project_id: scope } : {}),
          }),
        ),
      );
      void loadConfig();
      void refresh();
    });
  const start = () =>
    act("start", async () => {
      const queued = await api<{ run_id: string }>(`${BASE}/plans/${plan!.plan_id}/run`, json({ mode }));
      setPlan(null);
      await open(queued.run_id);
      await refresh();
    });
  const stop = () =>
    act("stop", async () => {
      await api(`${BASE}/runs/${run!.run_id}/stop`, json({}));
      await open(run!.run_id);
    });
  const review = (decision: Review["decision"], comment: string) =>
    act("review", async () => {
      await api(`${BASE}/runs/${run!.run_id}/review`, json({ decision, comment }));
      await open(run!.run_id);
      await refresh();
    });

  const chosen = config?.environments.find((e) => e.environment_id === environment);
  const spend = config?.spending.planning;
  const scenario = scenarios.find((s) => s.scenario_id === selected);
  const watching = config?.modes?.find((m) => m.mode === mode);

  return (
    <>
      <PageHeader
        title="Functional testing"
        description={
          canRun
            ? "Describe what to test, review the plan, then run it against a throwaway copy of the application."
            : canRead
              ? "Results and evidence of functional tests on your projects."
              : "Outcomes of functional tests on your projects."
        }
      />
      {error && (
        <Note tone="bad" role="alert">
          {error}
        </Note>
      )}
      <div className="stack-v">
        {canRun &&
          (options.length === 0 ? (
            <Empty title="No project to test in">Ask an administrator to assign you to a project.</Empty>
          ) : (
            <Panel title="New test" id="ft-new">
              <div className="stack-v gap-sm">
                <div className="row gap-sm" style={{ flexWrap: "wrap", alignItems: "flex-start" }}>
                  <div className="field" style={{ flex: "1 1 240px", maxWidth: 360 }}>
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
                  <div className="field" style={{ flex: "1 1 240px", maxWidth: 360 }}>
                    <label htmlFor="ft-environment">Testing environment</label>
                    <select
                      id="ft-environment"
                      className="select"
                      value={environment}
                      onChange={(e) => {
                        setEnvironment(e.target.value);
                        setPlan(null);
                      }}
                    >
                      {(config?.environments ?? []).map((e) => (
                        <option key={e.environment_id} value={e.environment_id} disabled={!!e.unavailable}>
                          {e.title}
                        </option>
                      ))}
                    </select>
                    <span className="hint">
                      {chosen?.unavailable || "Tests never run against live data: only isolated environments are offered."}
                    </span>
                  </div>
                </div>
                {scenarios.length > 0 && (
                  <div className="field" style={{ maxWidth: 732 }}>
                    <label htmlFor="ft-scenario">Scenario</label>
                    <select
                      id="ft-scenario"
                      className="select"
                      value={selected}
                      onChange={(e) => {
                        setSelected(e.target.value);
                        setPlan(null);
                      }}
                    >
                      <option value="">Let the planner choose from my description</option>
                      {scenarios.map((s) => (
                        <option key={s.scenario_id} value={s.scenario_id} disabled={!!s.unavailable}>
                          {s.title}
                        </option>
                      ))}
                    </select>
                    {scenario && <span className="hint">{scenario.description} Choosing it uses no model.</span>}
                  </div>
                )}
                {!selected && <div className="field">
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
                </div>}
                {!!config?.modes?.length && (
                  <div className="field" style={{ maxWidth: 360 }}>
                    <label htmlFor="ft-mode">Execution mode</label>
                    <select id="ft-mode" className="select" value={mode} onChange={(e) => setMode(e.target.value)}>
                      {config.modes.map((m) => (
                        <option key={m.mode} value={m.mode} disabled={!!m.unavailable}>
                          {m.title}
                        </option>
                      ))}
                    </select>
                    <span className="hint">{watching?.unavailable || watching?.description}</span>
                  </div>
                )}
                <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
                  <button
                    className="btn primary"
                    disabled={!!busy || (!selected && !instruction.trim()) || !!chosen?.unavailable}
                    onClick={() => void generate()}
                  >
                    Generate test plan
                  </button>
                  {busy === "plan" && <Spinner label="Planning" />}
                  {spend && (
                    <span className="meta">
                      Planning spend {money(spend.spent_usd)}
                      {spend.allowance_usd === null ? "" : ` of ${money(spend.allowance_usd)} allowed`}
                    </span>
                  )}
                </div>
              </div>
            </Panel>
          ))}
        {plan && <PlanPreview plan={plan} busy={!!busy} onRun={() => void start()} onDiscard={() => setPlan(null)} />}
        {run && (
          <div className="ft-watch">
            {active(run.status) && run.mode !== "headless" && <LivePreview runId={run.run_id} />}
            <Diagnostics key={run.run_id} run={run} />
          </div>
        )}
        {run && (
          <RunReport
            run={run}
            busy={!!busy}
            stopping={busy === "stop" || (active(run.status) && !!run.stop_requested_by)}
            onStop={() => void stop()}
            onReview={(decision, comment) => void review(decision, comment)}
          />
        )}
        {canRead && <RunHistory entries={entries} selected={run?.run_id} onOpen={(id) => void open(id)} />}
        {canReport && <QualityReport report={report} results={!canRead} />}
      </div>
    </>
  );
}
