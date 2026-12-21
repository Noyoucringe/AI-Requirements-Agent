import { useState } from "react";
import { api, errorMessage, json } from "../api";
import { Note, Panel } from "../ui";
import { BASE } from "./model";

type Case = { case_id: string; title: string; steps: unknown[]; problems: string[] };
type Suite = { suite_id: string; name: string; state: string; version: number; cases: Case[] };

/** Import a spreadsheet of smoke cases, approve exactly what was imported, and run it on the chosen application. */
export function SmokeSuites({ projectId, environmentId, device }: { projectId: string; environmentId: string; device: string }) {
  const [suite, setSuite] = useState<Suite | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [started, setStarted] = useState("");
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
  const upload = (file: File | undefined) => {
    if (!file) return;
    void act("import", async () => {
      const form = new FormData();
      form.set("project_id", projectId);
      form.set("file", file);
      setStarted("");
      setSuite(await api<Suite>(`${BASE}/smoke`, { method: "POST", body: form }));
    });
  };
  const problems = suite?.cases.filter((c) => c.problems.length) ?? [];
  return (
    <Panel title="Smoke suite" description="Cases written as a spreadsheet, run exactly as approved. No model is used.">
      <div className="stack-v gap-sm">
        <div className="field">
          <label htmlFor="smoke-file">Spreadsheet of cases (.xlsx or .csv)</label>
          <input id="smoke-file" type="file" accept=".xlsx,.csv" disabled={!!busy} onChange={(e) => upload(e.target.files?.[0])} />
          <span className="meta">
            Steps use a fixed grammar: open /path · click "Label" · fill "Label" with "value" · select "Label" option "value" · expect text "text" · expect page /path.{" "}
            <a href={`/api${BASE}/smoke/template.csv`} download>Download a template</a>
          </span>
        </div>
        {error && <Note tone="warn" role="alert">{error}</Note>}
        {suite && (
          <div className="stack-v gap-sm" role="group" aria-label="Imported suite">
            <p>{suite.name}: {suite.cases.length} cases{problems.length ? `, ${problems.length} with problems` : ""} · {suite.state === "approved" ? "approved" : "waiting for approval"}</p>
            {problems.length > 0 && (
              <ul>{problems.map((c) => <li key={c.case_id}>{c.case_id} {c.title}: {c.problems.join(" ")}</li>)}</ul>
            )}
            {suite.state !== "approved" && (
              <button type="button" className="btn" disabled={!!busy || problems.length > 0} onClick={() => void act("approve", async () => {
                await api(`${BASE}/smoke/${suite.suite_id}/approve`, json({ version: suite.version }));
                setSuite({ ...suite, state: "approved", version: suite.version + 1 });
              })}>Approve exactly these cases</button>
            )}
            {suite.state === "approved" && (
              <button type="button" className="btn primary" disabled={!!busy} onClick={() => void act("run", async () => {
                const made = await api<{ session_id: string }>(`${BASE}/sessions`, json({ strategy: "smoke", environment_id: environmentId, suite_id: suite.suite_id, device }));
                setStarted(made.session_id);
              })}>Run smoke suite</button>
            )}
            {started && <Note tone="info" role="status">The smoke suite is running. Results appear in the testing panel above.</Note>}
          </div>
        )}
      </div>
    </Panel>
  );
}
