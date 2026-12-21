import { useCallback, useEffect, useState } from "react";
import { Download, Play, Square } from "lucide-react";
import { api, date, errorMessage, json, titleCase } from "../api";
import { Note, Panel, Status } from "../ui";
import { Diagnostics } from "./Diagnostics";
import { ExplorationResults } from "./ExplorationResults";
import { LivePreview } from "./LivePreview";
import {
  active,
  BASE,
  evidenceUrl,
  money,
  sessionReportUrl,
  tone,
  type Bug,
  type Run,
  type Session,
  type SessionBrief,
  type SessionSetup,
} from "./model";

const POLL_MS = 1500;
type Mode = "autonomous" | "regression";
const DEVICE_NAMES: Record<string, string> = { android: "Android phone", iphone: "iPhone", tablet: "Tablet" };
const ORDER = ["desktop", "android", "iphone", "tablet"];
const REPORTS = "/api/functional-tests/reports/consolidated";

/** The newest finished session of each device profile on this application, as one report. */
function consolidatedLinks(sessions: SessionBrief[], environmentId: string | undefined) {
  const latest = new Map<string, SessionBrief>();
  for (const s of sessions) {
    const device = s.device ?? "desktop";
    if (s.finished_at && !active(s.status) && s.environment?.environment_id === environmentId && !latest.has(device)) latest.set(device, s);
  }
  const chosen = ORDER.filter((d) => latest.has(d)).map((d) => ({ device: d, session: latest.get(d)! }));
  const query = chosen.map((c) => `sessions=${c.session.session_id}`).join("&");
  return { chosen, pdf: `${REPORTS}.pdf?${query}`, xlsx: `${REPORTS}.xlsx?${query}` };
}

const MODES: [Mode, string][] = [["autonomous", "Autonomous AI Testing"], ["regression", "Regression Testing"]];
const SEVERITY = { critical: "bad", high: "bad", medium: "warn", low: "" } as const;
const WAITING: Record<string, string> = { pending: "waiting", not_run: "not run" };
const COVERED = {
  exercised: "Exercised",
  partly_exercised: "Partly exercised",
  not_exercised: "Not exercised",
  no_scenario: "No test yet",
} as const;

/** The existing diagnostics view needs the run itself, kept current while the run lasts. */
function RunDiagnostics({ runId }: { runId: string }) {
  const [run, setRun] = useState<Run | null>(null);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    const ask = async () => {
      let again = true;
      try {
        const next = await api<Run>(`${BASE}/runs/${runId}`);
        if (stopped) return;
        setRun(next);
        again = active(next.status);
      } catch {
        if (stopped) return;
      }
      if (again) timer = setTimeout(() => void ask(), POLL_MS);
    };
    void ask();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [runId]);
  return run ? <Diagnostics run={run} /> : null;
}

const Finding = ({ bug }: { bug: Bug }) => (
  <li>
    <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
      <span className={"chip " + SEVERITY[bug.severity]}>{titleCase(bug.severity)}</span>
      <b>{bug.title}</b>
    </div>
    <dl className="ft-now">
      <dt>Feature</dt>
      <dd>
        {bug.feature} · {bug.step}
      </dd>
      <dt>Expected</dt>
      <dd>{bug.expected || "–"}</dd>
      <dt>Actual</dt>
      <dd className="ft-pre">{bug.actual}</dd>
      <dt>Errors</dt>
      <dd>{bug.errors.length ? bug.errors.map((line) => <div key={line}>{line}</div>) : "None recorded."}</dd>
      <dt>Suspected cause</dt>
      <dd>
        {bug.cause || "Not established by the evidence."}
        {bug.model_causes.map((cause) => (
          <div key={cause} className="meta">
            Model: {cause}
          </div>
        ))}
      </dd>
    </dl>
    <details>
      <summary>Steps to reproduce, recommended fix and screenshots</summary>
      {bug.reproduce.map((step) => (
        <div key={step}>{step}</div>
      ))}
      <p>{bug.recommendation}</p>
      {!!bug.screenshots.length && (
        <ul className="ft-gallery">
          {bug.screenshots.map((name) => (
            <li key={name}>
              <a href={evidenceUrl(bug.run_id, name)} target="_blank" rel="noreferrer">
                <img src={evidenceUrl(bug.run_id, name)} alt={`Screenshot when "${bug.step}" failed`} />
              </a>
            </li>
          ))}
        </ul>
      )}
    </details>
  </li>
);

/** One action that runs every functional test, and what it found. Offered to the Organization Super User. */
export function TestingSession({ environment = null, device = "desktop" }: { environment?: { environment_id: string; name: string } | null; device?: string }) {
  const [strategy, setStrategy] = useState<Mode | null>(null);
  const [setup, setSetup] = useState<SessionSetup | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [watched, setWatched] = useState("");
  const [inspected, setInspected] = useState("");
  const [busy, setBusy] = useState<"" | "start" | "stop">("");
  const [error, setError] = useState("");

  const show = useCallback(async (id: string) => {
    const next = await api<Session>(`${BASE}/sessions/${id}`);
    setSession(next);
    // Between two scenarios no run is current: keep showing the last one until the next starts.
    if (next.current_run_id) setWatched(next.current_run_id);
  }, []);
  const load = useCallback(async () => {
    const next = await api<SessionSetup>(`${BASE}/sessions`);
    setSetup(next);
    if (next.sessions[0]) await show(next.sessions[0].session_id);
  }, [show]);

  useEffect(() => {
    load().catch((e) => setError(errorMessage(e)));
  }, [load]);

  // Progress: ask again while the session is unfinished.
  useEffect(() => {
    if (!session || session.finished) return;
    const timer = setTimeout(() => {
      show(session.session_id)
        .then(() => setError(""))
        .catch((e) => {
          setError(errorMessage(e));
          setSession({ ...session }); // keep asking: one failed request is not the end of the session
        });
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [session, show]);

  const selected = environment ? "autonomous" : strategy ?? (setup?.autonomous ? "autonomous" : "regression");
  // A server from before autonomous testing says nothing about it.
  // On an authorized application the server's own answer for this person decides: someone granted access to a project is
  // not the Super User, whom the built-in copy is reserved for.
  const blocked = environment && setup?.environment_unavailable !== undefined ? setup.environment_unavailable
    : selected === "regression" ? setup?.unavailable : setup?.autonomous ? ""
    : setup?.autonomous_unavailable ?? "This server does not offer autonomous testing yet. Restart it on this version.";
  const start = async () => {
    setBusy("start");
    setError("");
    try {
      await api(`${BASE}/sessions`, json(environment ? { strategy: "environment", environment_id: environment.environment_id, device }
        : selected === "autonomous" ? { strategy: selected, device } : {}));
      setWatched("");
      setInspected("");
      await load();
    } catch (e) {
      setError(errorMessage(e));
      await load().catch(() => {}); // if one is already running, show it
    }
    setBusy("");
  };
  const stop = async (id: string) => {
    setBusy("stop");
    setError("");
    try {
      await api(`${BASE}/sessions/${id}/stop`, json({}));
      await show(id);
    } catch (e) {
      setError(errorMessage(e));
    }
    setBusy("");
  };

  const exploring = session?.strategy === "autonomous" || session?.strategy === "replay" || session?.strategy === "smoke";
  const running = !!session && !session.finished;
  const totals = session?.totals;
  const total = session?.scenarios.length ?? 0;
  const done = totals ? total - totals.pending - totals.running : 0;
  const current = session?.scenarios.find((s) => s.status === "running");
  const earlier = setup?.sessions.filter((s) => s.session_id !== session?.session_id) ?? [];

  const links = consolidatedLinks(setup?.sessions ?? [], environment?.environment_id);
  const reports = !running && environment && links.chosen.length > 0 && (
    <div className="stack-v gap-sm" role="group" aria-label="Consolidated report">
      <b>Consolidated report</b>
      <span className="meta">
        One report for the latest finished session of each device profile on {environment.name}:{" "}
        {links.chosen.map((c) => DEVICE_NAMES[c.device] ?? "Desktop").join(", ")}. Device profiles are browser emulation, not native apps.
      </span>
      <span className="row gap-sm">
        <a className="btn sm" href={links.pdf} download>Consolidated PDF</a>
        <a className="btn sm" href={links.xlsx} download>Consolidated Excel</a>
      </span>
    </div>
  );

  const previous = !running && earlier.length > 0 && (
        <details>
          <summary>Earlier sessions</summary>
          <ul>
            {earlier.map((s) => (
              <li key={s.session_id}>
                {date(s.requested_at)} · {s.summary || titleCase(s.status)}{" "}
                <button type="button" className="btn sm ghost" onClick={() => {
                  setInspected("");
                  void show(s.session_id).catch((e) => setError(errorMessage(e)));
                }}>Inspect {s.strategy ?? "regression"}</button>
                {!active(s.status) && (
                  <a href={sessionReportUrl(s.session_id)} download>
                    PDF report
                  </a>
                )}
              </li>
            ))}
          </ul>
        </details>
  );

  return (
    <div className="stack-v gap-md ft-session">
      <Panel
        title="Functional testing"
        description={environment
          ? `An AI agent explores ${environment.name}, only within what has been authorized for it, and reports only what it checked.`
          : selected === "autonomous"
          ? "An AI agent explores a throwaway copy with synthetic accounts, decides what to test from what it sees, and reports only what it checked."
          : "Runs every test against a throwaway copy of the application, with synthetic accounts. Your data and your sign-in are not touched."}
        id="ft-session"
        actions={
          <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
            {running ? (
              <button
                type="button"
                className="btn lg danger"
                disabled={busy === "stop" || !!session.stop_requested_by}
                onClick={() => void stop(session.session_id)}
              >
                <Square aria-hidden />
                {busy === "stop" || session.stop_requested_by ? "Stopping…" : exploring ? "Stop Testing" : "Stop Test"}
              </button>
            ) : (
              <button
                type="button"
                className="btn lg primary"
                disabled={!setup || !!blocked || busy === "start"}
                onClick={() => void start()}
              >
                <Play aria-hidden />
                {busy === "start" ? "Starting…" : "Run Functional Testing"}
              </button>
            )}
            {session?.finished && (
              <a className="btn lg" href={sessionReportUrl(session.session_id)} download>
                <Download aria-hidden />
                Download PDF Report
              </a>
            )}
            {session?.finished && exploring && (
              <a className="btn lg" href={sessionReportUrl(session.session_id).replace(".pdf", ".xlsx")} download>
                <Download aria-hidden />
                Download Excel Report
              </a>
            )}
          </div>
        }
      >
        <div className="stack-v gap-sm">
          {error && (
            <Note tone="bad" role="alert">
              {error}
            </Note>
          )}
          {setup && !running && !environment && (
            <div className="stack-v gap-sm">
              <div className="seg" role="group" aria-label="Testing mode" style={{ alignSelf: "flex-start", flexWrap: "wrap" }}>
                {MODES.map(([mode, label]) => (
                  <button key={mode} type="button" className={selected === mode ? "on" : ""} aria-pressed={selected === mode}
                    onClick={() => setStrategy(mode)}>{label}</button>
                ))}
              </div>
              <p className="meta">{selected === "autonomous"
                ? "Discovers features and chooses every action itself. Coverage is partial, and model spend is capped at " + money(setup.cost_limit ?? 0) + " per run."
                : "Runs the " + setup.scenarios.length + " registered scenarios, the same way each time."}</p>
            </div>
          )}
          {exploring && session && <div role="status"><Status value={session.status} tone={tone(session.status)} /> {session.summary || (session.exploration?.tests.length ? "Exploring the test copy…" : "Preparing isolated exploration…")}
            {session.exploration?.device && session.exploration.device !== "desktop" && (
              <span className="meta"> · Device: {DEVICE_NAMES[session.exploration.device] ?? session.exploration.device} (browser emulation, not a native app)</span>
            )}</div>}
          {setup && !running && blocked && <Note tone="warn">{selected === "regression"
            ? "Testing cannot run on this server: " : "Autonomous AI Testing is not available: "}{blocked}</Note>}
          {setup && !session && selected === "regression" && (
            <p className="meta">No test has run yet. {setup.scenarios.length} scenarios are ready to run.</p>
          )}
          {session && !exploring && totals && (
            <>
              <div className="row gap-sm" style={{ flexWrap: "wrap" }} aria-live="polite">
                <Status value={session.status} tone={tone(session.status)} />
                <span>{session.finished ? session.summary : `${done} of ${total} scenarios finished`}</span>
              </div>
              <progress className="ft-progress" value={done} max={total} aria-label="Execution progress" />
              <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
                <span className="chip ok">{totals.passed} passed</span>
                <span className="chip bad">{totals.failed} failed</span>
                <span className="chip warn">{totals.blocked} blocked</span>
                {totals.cancelled + totals.not_run > 0 && <span className="chip">{totals.cancelled + totals.not_run} not completed</span>}
                <span className="meta">
                  Started by {session.requested_by}, {date(session.requested_at)}
                </span>
              </div>
              {current && (
                <p role="status">
                  Testing now: <b>{current.title}</b>
                  {current.current_step &&
                    ` · step ${Math.min(current.steps_finished + 1, current.steps_total)} of ${current.steps_total}: ${current.current_step.title} (as ${current.current_step.actor})`}
                </p>
              )}
            </>
          )}
        </div>
      </Panel>
      {running && watched && (
        <div className="ft-watch">
          <LivePreview runId={watched} />
          <RunDiagnostics key={watched} runId={watched} />
        </div>
      )}
      {exploring && session && <>
        <ExplorationResults session={session} refresh={async (id) => {
          if (id !== session.session_id) await load();
          else await show(id);
        }} />
        {session.finished && session.current_run_id && <RunDiagnostics key={session.current_run_id} runId={session.current_run_id} />}
        {reports}
        {previous}
      </>}
      {session && !exploring && (
        <Panel title={session.finished ? "Results" : "Results so far"} id="ft-results">
          <div className="stack-v gap-sm">
            <div className="tbl-wrap">
              <table className="tbl">
                <caption className="sr-only">Features tested in this session</caption>
                <thead>
                  <tr>
                    <th>Feature tested</th>
                    <th>Result</th>
                    <th>Steps passed</th>
                    <th>
                      <span className="sr-only">Evidence</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {session.scenarios.map((s) => (
                    <tr key={s.scenario_id} aria-current={s.status === "running" || undefined}>
                      <td>
                        {s.title}
                        {s.summary && s.status !== "passed" && <div className="meta">{s.summary}</div>}
                      </td>
                      <td>
                        <Status value={WAITING[s.status] ?? s.status} tone={s.status in WAITING ? "neu" : tone(s.status)} />
                      </td>
                      <td className="nowrap">{s.run_id ? `${s.steps_passed} of ${s.steps_total}` : "–"}</td>
                      <td>
                        {session.finished && s.run_id && (
                          <button
                            type="button"
                            className="btn sm ghost"
                            aria-pressed={inspected === s.run_id}
                            aria-label={`Diagnostics of ${s.title}`}
                            onClick={() => setInspected(inspected === s.run_id ? "" : s.run_id!)}
                          >
                            Diagnostics
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {session.finished && inspected && <RunDiagnostics key={inspected} runId={inspected} />}
            {session.bugs.length > 0 ? (
              <>
                <h3 className="ch">What failed</h3>
                <ul className="ft-bugs" aria-label="Detected bugs">
                  {session.bugs.map((bug) => (
                    <Finding key={bug.bug_id} bug={bug} />
                  ))}
                </ul>
              </>
            ) : (
              session.finished && (
                <p>
                  {totals && totals.passed + totals.blocked > 0
                    ? "No bug was detected in the scenarios that finished."
                    : "No scenario finished, so nothing was checked."}
                </p>
              )
            )}
            {session.finished && (
              <details>
                <summary>What these tests did not cover</summary>
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead>
                      <tr>
                        <th>Feature</th>
                        <th>In this session</th>
                        <th>Not checked</th>
                      </tr>
                    </thead>
                    <tbody>
                      {session.coverage.map((row) => (
                        <tr key={row.feature}>
                          <td>{row.feature}</td>
                          <td>{COVERED[row.coverage]}</td>
                          <td>{row.not_checked}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <ul className="meta">
                  {session.never_tested.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              </details>
            )}
            {previous}
          </div>
        </Panel>
      )}
    </div>
  );
}
