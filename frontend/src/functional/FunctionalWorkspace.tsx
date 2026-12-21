import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, json } from "../api";
import type { AccessMe } from "../access/model";
import type { Catalog } from "../Projects";
import { Note, Panel, Status } from "../ui";
import { FunctionalTests } from "./FunctionalTests";
import { SmokeSuites } from "./SmokeSuites";
import { TestingSession } from "./TestingSession";
import { AccessManagement, RequestAccess, useAccessStatus, useDecisionNotice } from "./AccessRequests";

export type Environment = {
  environment_id: string;
  project_id: string;
  name: string;
  type: string;
  base_url: string;
  scope: { paths?: string[] } | null;
  allowed_writes: { method: string; path: string }[];
  auth: { method: string; credential_ref?: string };
  read_only: boolean;
  authorization: { state: string; current: boolean; note?: string | null };
};

const URL = "/functional-tests/environments";
const BUILT_IN = "built-in";
type Check = { name: string; ok: boolean; detail: string };
type Connection = { state: string; ok: boolean; message: string; status?: number; tunnel?: boolean };
type Listing = { types: string[]; environments: Environment[] };

const DEVICES: [string, string][] = [
  ["desktop", "Desktop"],
  ["android", "Android phone (browser emulation)"],
  ["iphone", "iPhone (browser emulation)"],
  ["tablet", "Tablet (browser emulation)"],
];

/** The AI Functional Testing workspace: choose an authorized application, check it, run, watch, and report. */
export function FunctionalWorkspace({ me, held, catalog }: { me: AccessMe; held: Set<string>; catalog: Catalog }) {
  const operator = held.has("functional_tests.run_all");
  const manage = held.has("testing_environments.manage");
  const projects = catalog.projects.map((p) => ({ project_id: p.project_id, name: p.name }));
  // The catalog can still be loading when this mounts (a reload, a deep link): the first project is the default whenever
  // nothing valid was picked, never an empty value that lists no applications.
  const [picked, setProjectId] = useState("");
  const projectId = projects.some((p) => p.project_id === picked) ? picked : (projects[0]?.project_id ?? "");
  const [list, setList] = useState<Listing | null>(null);
  const [target, setTarget] = useState(BUILT_IN);
  const [device, setDevice] = useState("desktop");
  const [checks, setChecks] = useState<Check[]>([]);
  const [connection, setConnection] = useState<Connection | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [form, setForm] = useState({ name: "", type: "staging", base_url: "", scope: "/", reference: "", writes: "", confirm: false });

  const load = useCallback(async () => {
    if (!projectId || !held.has("testing_environments.read")) return;
    setList(await api<Listing>(`${URL}?project_id=${encodeURIComponent(projectId)}`));
  }, [projectId, held]);
  useEffect(() => {
    load().catch((e) => setError(errorMessage(e)));
  }, [load]);

  const chosen = list?.environments.find((e) => e.environment_id === target) ?? null;
  const act = async (key: string, run: () => Promise<void>) => {
    setBusy(key);
    setError("");
    try {
      await run();
    } catch (e) {
      setError(errorMessage(e));
    }
    setBusy("");
  };
  const validate = (id: string) =>
    act("validate", async () => {
      setConnection(null);
      const names = await api<{ checks: Check[] }>(`${URL}/${id}/validate`, json({}));
      setChecks(names.checks);
      setConnection(await api<Connection>(`${URL}/${id}/connect`, json({})));
    });
  const authorize = (id: string) =>
    act("authorize", async () => {
      await api(`${URL}/${id}/authorize`, json({ note: "Authorized for synthetic data only." }));
      await load();
    });
  const create = () =>
    act("create", async () => {
      const writes = form.writes.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
        const [method, path] = l.split(/\s+/);
        return { method, path };
      });
      const made = await api<Environment>(URL, json({
        project_id: projectId, name: form.name, type: form.type, base_url: form.base_url,
        scope: { paths: form.scope.split(",").map((p) => p.trim()).filter(Boolean) },
        auth: form.reference ? { method: "form", credential_ref: form.reference } : { method: "none" },
        allowed_writes: writes, confirmed_non_production: form.confirm,
      }));
      setForm({ ...form, name: "", base_url: "" });
      await load();
      setTarget(made.environment_id);
    });

  if (!operator) return <TesterWorkspace me={me} />;

  const runnable = target === BUILT_IN || (chosen?.authorization.current ?? false);
  return (
    <div className="stack-v gap-md ft-workspace">
      <AccessManagement />
      <Panel title="A. Application configuration" description="Choose what to test. Only addresses authorized here can be reached.">
        <div className="stack-v gap-sm">
          {error && <Note tone="bad" role="alert">{error}</Note>}
          {projects.length > 1 && (
            <div className="field"><label htmlFor="fw-project">Project</label>
              <select id="fw-project" value={projectId} onChange={(e) => { setProjectId(e.target.value); setTarget(BUILT_IN); setChecks([]); setConnection(null); }}>
                {projects.map((p) => <option key={p.project_id} value={p.project_id}>{p.name}</option>)}
              </select></div>
          )}
          <div className="field"><label htmlFor="fw-target">Application</label>
            <select id="fw-target" value={target} onChange={(e) => { setTarget(e.target.value); setChecks([]); setConnection(null); }}>
              <option value={BUILT_IN}>Requirements Studio (built-in test copy)</option>
              {list?.environments.map((e) => (
                <option key={e.environment_id} value={e.environment_id}>
                  {e.name} · {e.base_url}{e.authorization.current ? "" : " (not authorized)"}
                </option>
              ))}
            </select></div>
          {chosen && (
            <div className="stack-v gap-sm">
              <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
                <span className="chip">{chosen.type}</span>
                <Status value={chosen.authorization.current ? "authorized" : chosen.authorization.state === "authorized" ? "changed" : chosen.authorization.state} />
                <span className="meta">
                  Scope {(chosen.scope?.paths ?? ["/"]).join(", ")} · {chosen.read_only ? "read only" : `${chosen.allowed_writes.length} permitted change(s)`} · sign-in {chosen.auth.method}
                  {chosen.auth.credential_ref ? ` (credential ${chosen.auth.credential_ref})` : ""}
                </span>
              </div>
              <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
                <button type="button" className="btn" disabled={!!busy} onClick={() => void validate(chosen.environment_id)}>
                  {busy === "validate" ? "Checking…" : "Validate Connection"}
                </button>
                {manage && !chosen.authorization.current && (
                  <button type="button" className="btn" disabled={!!busy} onClick={() => void authorize(chosen.environment_id)}>Authorize this application</button>
                )}
              </div>
              {connection && (
                <Note tone={connection.ok ? "info" : "warn"} role="status">{connection.message}</Note>
              )}
              {checks.length > 0 && (
                <ul>{checks.map((c) => <li key={c.name}>{c.ok ? "✓" : "✗"} {c.name}{c.detail && ` · ${c.detail}`}</li>)}</ul>
              )}
            </div>
          )}
          {manage && projectId && (
            <details>
              <summary>Add an application</summary>
              <div className="stack-v gap-sm">
                <div className="field"><label htmlFor="fw-name">Application name</label>
                  <input id="fw-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
                <div className="field"><label htmlFor="fw-url">Website URL</label>
                  <input id="fw-url" value={form.base_url} placeholder="https://staging.example.com or https://name-5173.region.devtunnels.ms"
                    onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
                  <span className="meta">A Dev Tunnel must be reachable from the testing server. A tunnel that asks for sign-in or shows a warning page is reported, never bypassed.</span></div>
                <div className="field"><label htmlFor="fw-type">Environment type</label>
                  <select id="fw-type" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>
                    {(list?.types ?? ["staging"]).map((t) => <option key={t}>{t}</option>)}
                  </select></div>
                <div className="field"><label htmlFor="fw-scope">Authorized scope: pages (comma separated)</label>
                  <input id="fw-scope" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })} /></div>
                <div className="field"><label htmlFor="fw-ref">Sign-in credential reference (optional)</label>
                  <input id="fw-ref" value={form.reference} placeholder="NAME" onChange={(e) => setForm({ ...form, reference: e.target.value })} />
                  <span className="meta">A name only. The account lives on the server; no password is entered here.</span></div>
                <div className="field"><label htmlFor="fw-writes">Permitted changes, one per line (METHOD /path); none means read only</label>
                  <textarea id="fw-writes" rows={3} value={form.writes} onChange={(e) => setForm({ ...form, writes: e.target.value })} /></div>
                <label className="row gap-sm"><input type="checkbox" checked={form.confirm} onChange={(e) => setForm({ ...form, confirm: e.target.checked })} />
                  This is not a production system, and it holds only disposable data.</label>
                <button type="button" className="btn" disabled={!!busy || !form.name || !form.base_url} onClick={() => void create()}>Add application</button>
              </div>
            </details>
          )}
        </div>
      </Panel>

      <TestingConfiguration device={device} setDevice={setDevice} />

      {!runnable && (
        <Note tone="warn">This application is not currently authorized, so testing cannot start. {manage ? "Validate it, then authorize it above." : "Ask the Super User to authorize it."}</Note>
      )}
      {runnable && (
        <TestingSession key={"session-" + target} device={device} environment={chosen ? { environment_id: chosen.environment_id, name: chosen.name } : null} />
      )}
      {runnable && manage && chosen && projectId && <SmokeSuites key={"smoke-" + chosen.environment_id} projectId={projectId} environmentId={chosen.environment_id} device={device} />}
      <details>
        <summary>Regression plans and run history of Requirements Studio</summary>
        <FunctionalTests me={me} />
      </details>
    </div>
  );
}

function TestingConfiguration({ device, setDevice }: { device: string; setDevice: (value: string) => void }) {
  const [scopeMode, setScopeMode] = useState<"site" | "page">("site");
  const [page, setPage] = useState("/");
  return (
    <Panel title="B. Testing configuration" description="How the agent tests. Browser emulation is not native mobile application testing.">
        <div className="stack-v gap-sm">
          <p className="meta">
            Mode: <b>Autonomous AI Testing</b>. The agent discovers features, and where the project has approved requirements it
            derives and checks positive, negative and boundary cases from them first. Regression Testing of Requirements Studio
            itself is under the built-in application.
          </p>
          <div className="field"><label htmlFor="fw-device">Device</label>
            <select id="fw-device" value={device} onChange={(e) => setDevice(e.target.value)}>
              {DEVICES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            {device !== "desktop" && (
              <span className="meta">The same browser at this screen size, with touch and the device's user-agent. It finds layout and
                responsiveness problems; it does not run a native Android or iOS app. Results are labelled with the device.</span>
            )}</div>
          <div className="seg" role="group" aria-label="Scope" style={{ alignSelf: "flex-start" }}>
            <button type="button" className={scopeMode === "site" ? "on" : ""} aria-pressed={scopeMode === "site"} onClick={() => setScopeMode("site")}>Entire authorized site</button>
            <button type="button" className={scopeMode === "page" ? "on" : ""} aria-pressed={scopeMode === "page"} disabled onClick={() => setScopeMode("page")}>A specific page · not available yet</button>
          </div>
          {scopeMode === "page" && <input aria-label="Page" value={page} onChange={(e) => setPage(e.target.value)} />}
        </div>
    </Panel>
  );
}

type Reachable = Environment & { available: boolean };

/** What a person who is not the Super User sees: the projects they may test, their authorized applications and, for
 * any other project, a request for access. Everything shown here is decided by the server. */
function TesterWorkspace({ me }: { me: AccessMe }) {
  const { status, error, refresh } = useAccessStatus(true);
  const announce = useDecisionNotice(status);
  const runnable = (status?.projects ?? []).filter((p) => p.state === "default" || p.state === "granted");
  const grantKey = runnable.map((p) => p.project_id).join(",");
  const [projectId, setProjectId] = useState("");
  const [apps, setApps] = useState<Reachable[]>([]);
  const [target, setTarget] = useState("");
  const [device, setDevice] = useState("desktop");
  const [problem, setProblem] = useState("");
  useEffect(() => {
    if (!runnable.length) {
      setApps([]);
      return;
    }
    api<{ environments: Reachable[] }>("/functional-tests/access/environments")
      .then((r) => {
        setProblem("");
        setApps(r.environments);
      })
      .catch((e) => setProblem(errorMessage(e)));
  }, [grantKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const project = runnable.find((p) => p.project_id === projectId) ?? runnable[0];
  const here = apps.filter((a) => a.project_id === project?.project_id);
  const chosen = here.find((a) => a.environment_id === target) ?? here.find((a) => a.available) ?? here[0] ?? null;
  return (
    <div className="stack-v gap-md ft-workspace">
      {announce && <Note tone={announce.startsWith("Access granted") ? "info" : "warn"} role="status">{announce}</Note>}
      {error && <Note tone="warn" role="alert">Access could not be checked: {error}</Note>}
      {problem && <Note tone="warn" role="alert">{problem}</Note>}
      {status && !runnable.length && (
        <Panel title="AI Functional Testing" description="Tests an authorized web application with an AI agent.">
          <Note tone="info">You do not have access to run functional tests yet. Ask the Super User for access to a project below.</Note>
        </Panel>
      )}
      {runnable.length > 0 && project && (
        <>
          <Panel title="A. Application configuration" description="Choose what to test. Only applications the Super User has authorized can be tested.">
            <div className="stack-v gap-sm">
              {runnable.length > 1 && (
                <div className="field"><label htmlFor="tw-project">Project</label>
                  <select id="tw-project" value={project.project_id} onChange={(e) => setProjectId(e.target.value)}>
                    {runnable.map((p) => <option key={p.project_id} value={p.project_id}>{p.name}</option>)}
                  </select></div>
              )}
              <p className="meta">
                You may run tests on <b>{project.name}</b> {project.state === "granted" ? "by the Super User's approval" : "through your role"}.
              </p>
              {here.length === 0 ? (
                <Note tone="info">No application has been added for this project. The Super User adds and authorizes the applications that may be tested.</Note>
              ) : (
                <div className="field"><label htmlFor="tw-target">Application</label>
                  <select id="tw-target" value={chosen?.environment_id ?? ""} onChange={(e) => setTarget(e.target.value)}>
                    {here.map((a) => (
                      <option key={a.environment_id} value={a.environment_id}>{a.name} · {a.base_url}{a.available ? "" : " (not authorized)"}</option>
                    ))}
                  </select></div>
              )}
            </div>
          </Panel>
          <TestingConfiguration device={device} setDevice={setDevice} />
          {chosen && !chosen.available && (
            <Note tone="warn">This application is not currently authorized, so testing cannot start. Ask the Super User to authorize it.</Note>
          )}
          {chosen?.available && (
            <TestingSession key={chosen.environment_id} device={device} environment={{ environment_id: chosen.environment_id, name: chosen.name }} />
          )}
        </>
      )}
      {status && <RequestAccess status={status} refresh={refresh} />}
      <details>
        <summary>Results of functional tests you may read</summary>
        <FunctionalTests me={me} />
      </details>
    </div>
  );
}
