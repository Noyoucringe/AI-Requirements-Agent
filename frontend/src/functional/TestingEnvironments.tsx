import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, json } from "../api";
import { Note, Panel, Status } from "../ui";

const URL = "/api/functional-tests/environments";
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
type Check = { name: string; ok: boolean; detail: string };
type Listing = { types: string[]; environments: Environment[] };

/** Authorized web applications a testing session may be pointed at. Credentials are named, never entered. */
export function TestingEnvironments({ projects, canManage, onStarted }: {
  projects: { project_id: string; name: string }[];
  canManage: boolean;
  onStarted: () => void;
}) {
  const [projectId, setProjectId] = useState(projects[0]?.project_id ?? "");
  const [list, setList] = useState<Listing | null>(null);
  const [checks, setChecks] = useState<Record<string, Check[]>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [form, setForm] = useState({ name: "", type: "staging", base_url: "", scope: "/", reference: "", writes: "" });

  const load = useCallback(async () => {
    if (!projectId) return;
    setList(await api<Listing>(`${URL}?project_id=${encodeURIComponent(projectId)}`));
  }, [projectId]);
  useEffect(() => {
    load().catch((e) => setError(errorMessage(e)));
  }, [load]);

  const act = async (key: string, run: () => Promise<void>) => {
    setBusy(key);
    setError("");
    try {
      await run();
      await load();
    } catch (e) {
      setError(errorMessage(e));
    }
    setBusy("");
  };
  const create = () =>
    act("create", async () => {
      const writes = form.writes.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
        const [method, path] = l.split(/\s+/);
        return { method, path };
      });
      await api(URL, json({
        project_id: projectId, name: form.name, type: form.type, base_url: form.base_url,
        scope: { paths: form.scope.split(",").map((p) => p.trim()).filter(Boolean) },
        auth: form.reference ? { method: "form", credential_ref: form.reference } : { method: "none" },
        allowed_writes: writes,
      }));
      setForm({ ...form, name: "", base_url: "" });
    });
  const validate = (id: string) =>
    act("validate" + id, async () => {
      const result = await api<{ checks: Check[] }>(`${URL}/${id}/validate`, json({}));
      setChecks((c) => ({ ...c, [id]: result.checks }));
    });
  const decide = (id: string, operation: "authorize" | "revoke") =>
    act(operation + id, async () => {
      await api(`${URL}/${id}/${operation}`, json({ note: operation === "authorize" ? "Authorized for synthetic data only." : "" }));
    });

  const start = (id: string) =>
    act("start" + id, async () => {
      await api(`/api/functional-tests/sessions`, json({ strategy: "environment", environment_id: id }));
      onStarted();
    });
  return (
    <Panel title="Testing environments" description="Applications a testing session may open. Only the destinations listed here can be reached.">
      <div className="stack-v gap-sm">
        {projects.length > 1 && (
          <div className="field"><label htmlFor="te-project">Project</label>
            <select id="te-project" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
              {projects.map((p) => <option key={p.project_id} value={p.project_id}>{p.name}</option>)}
            </select></div>
        )}
        {error && <Note tone="bad" role="alert">{error}</Note>}
        {list?.environments.length === 0 && <p className="meta">No testing environment has been added for this project.</p>}
        {list?.environments.map((e) => (
          <div key={e.environment_id} className="stack-v gap-sm">
            <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
              <b>{e.name}</b>
              <span className="chip">{e.type}</span>
              <Status value={e.authorization.current ? "authorized" : e.authorization.state === "authorized" ? "changed" : e.authorization.state} />
              <span className="meta">{e.base_url} · {e.read_only ? "read only" : `${e.allowed_writes.length} permitted change(s)`} · sign-in {e.auth.method}
                {e.auth.credential_ref ? ` (${e.auth.credential_ref})` : ""}</span>
            </div>
            {canManage && (
              <div className="row gap-sm">
                <button className="btn sm" disabled={!!busy} onClick={() => void validate(e.environment_id)}>Validate</button>
                <button className="btn sm" disabled={!!busy} onClick={() => void decide(e.environment_id, "authorize")}>Authorize</button>
                <button className="btn sm" disabled={!!busy} onClick={() => void decide(e.environment_id, "revoke")}>Revoke</button>
                {e.authorization.current && (
                  <button className="btn sm" disabled={!!busy} onClick={() => void start(e.environment_id)}>Start testing</button>
                )}
              </div>
            )}
            {checks[e.environment_id] && (
              <ul>{checks[e.environment_id].map((c) => (
                <li key={c.name}>{c.ok ? "✓" : "✗"} {c.name}{c.detail && ` · ${c.detail}`}</li>
              ))}</ul>
            )}
          </div>
        ))}
        {canManage && (
          <details>
            <summary>Add an environment</summary>
            <div className="stack-v gap-sm">
              <div className="field"><label htmlFor="te-name">Name</label>
                <input id="te-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
              <div className="field"><label htmlFor="te-type">Type</label>
                <select id="te-type" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>
                  {(list?.types ?? ["staging"]).map((t) => <option key={t}>{t}</option>)}
                </select></div>
              <div className="field"><label htmlFor="te-url">Base address</label>
                <input id="te-url" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} placeholder="https://staging.example.com" /></div>
              <div className="field"><label htmlFor="te-scope">Pages in scope (comma separated)</label>
                <input id="te-scope" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })} /></div>
              <div className="field"><label htmlFor="te-ref">Credential reference</label>
                <input id="te-ref" value={form.reference} onChange={(e) => setForm({ ...form, reference: e.target.value })} placeholder="NAME" />
                <span className="meta">A name only. The account is set on the server; a password is never entered here.</span></div>
              <div className="field"><label htmlFor="te-writes">Permitted changes (one per line: METHOD /path)</label>
                <textarea id="te-writes" rows={3} value={form.writes} onChange={(e) => setForm({ ...form, writes: e.target.value })} /></div>
              <button className="btn" disabled={!!busy || !form.name || !form.base_url} onClick={() => void create()}>Add environment</button>
            </div>
          </details>
        )}
      </div>
    </Panel>
  );
}
