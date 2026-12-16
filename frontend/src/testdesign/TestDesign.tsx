import { useCallback, useEffect, useMemo, useState } from "react";
import { Download, FlaskConical, GitBranch, Plus, ShieldCheck, TestTube2 } from "lucide-react";
import { api, errorMessage, json, type RecordItem } from "../api";
import type { AccessMe } from "../access/model";
import { inProject } from "../scope";
import { Confirm, Empty, Note, PageHeader, Panel, Spinner, Status } from "../ui";

export type TestPanel = "scenarios" | "cases" | "coverage" | "trace" | "ac" | "submit" | "review" | "tests";

type Hist = { version: number; sequence: number };
type Scenario = Hist & {
  scenario_id: string; requirement_id: string; title: string; objective: string; kind: string; priority: string;
  status: string; criterion_refs: string[]; review_note?: string;
};
type Step = { action: string; expected: string };
type TestCase = Hist & {
  case_id: string; scenario_id: string; requirement_id: string; title: string; preconditions: string[]; steps: Step[];
  test_data: string; expected_result: string; automation: string; status: string; criterion_refs: string[]; review_note?: string;
};
type Trace = {
  requirement_id: string; title: string; version: number; has_template: boolean; scenario_count: number; case_count: number;
  criteria: { ref: string; title: string; scenarios: { id: string; status: string }[]; cases: { id: string; status: string }[]; has_case: boolean; has_approved_case: boolean }[];
};
type Coverage = {
  requirements: number; criteria: number; scenarios: number; cases: number;
  covered_by_case: number | null; covered_by_approved_case: number | null;
  without_template: string[]; uncovered: { requirement_id: string; criterion: string }[]; basis: string;
};

const BASE = "/test-design";
const pct = (n: number | null) => (n === null ? "–" : `${Math.round(n * 100)}%`);
const REQUIRED: Record<TestPanel, string> = {
  scenarios: "test_scenarios.read", cases: "test_cases.read", coverage: "coverage.read", trace: "traceability.read",
  ac: "traceability.read", submit: "test_scenarios.edit", review: "test_scenarios.review", tests: "test_scenarios.read",
};

/** The projects where the caller holds `permission`, from the server's own capability list. */
function projectsWith(me: AccessMe, permission: string) {
  return me.capabilities.projects.filter((p) => p.permissions.includes(permission));
}

function ProjectBar({ options, value, onChange }: { options: { project_id: string; name: string }[]; value: string; onChange: (id: string) => void }) {
  return (
    <div className="field" style={{ maxWidth: 360 }}>
      <label htmlFor="td-project">Project</label>
      <select id="td-project" className="select" value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map((p) => (
          <option key={p.project_id} value={p.project_id}>{p.name}</option>
        ))}
      </select>
    </div>
  );
}

function useList<T>(path: string, project: string) {
  const [rows, setRows] = useState<T[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    setError("");
    api<T[]>(inProject(path, project)).then(setRows).catch((e) => {
      setRows(null);
      setError(errorMessage(e));
    });
  }, [path, project]);
  useEffect(load, [load]);
  return { rows, error, load };
}

function Failure({ error, retry }: { error: string; retry: () => void }) {
  return error ? (
    <Note tone="bad" role="alert">
      {error}{" "}
      <button className="btn ghost" onClick={retry}>Retry</button>
    </Note>
  ) : null;
}

function Refs({ refs }: { refs: string[] }) {
  return <>{refs.length ? refs.join(", ") : <span className="meta">None</span>}</>;
}

/** Row actions the server allows; the server decides again on every request. */
function Actions<T extends Hist & { status: string; review_note?: string }>({
  kind, id, row, can, project, onDone, onError, onEdit,
}: {
  kind: "scenarios" | "cases"; id: string; row: T; can: Set<string>; project: string;
  onDone: (m: string) => void; onError: (m: string) => void; onEdit: () => void;
}) {
  const perm = kind === "scenarios" ? "test_scenarios" : "test_cases";
  const [deciding, setDeciding] = useState<"" | "approve" | "reject" | "return">("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = { version: row.version, sequence: row.sequence };
  const call = async (path: string, init: RequestInit, done: string) => {
    setBusy(true);
    try {
      await api(inProject(`${BASE}/${kind}/${id}${path}`, project), init);
      setDeciding("");
      setNote("");
      onDone(done);
    } catch (e) {
      setDeciding("");
      onError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  const editable = row.status === "draft" || row.status === "rejected";
  return (
    <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
      {can.has(`${perm}.edit`) && editable && (
        <>
          <button className="btn ghost" onClick={onEdit}>Edit</button>
          <button className="btn ghost" disabled={busy} onClick={() => void call("/submit", json(guard), `${id} submitted for review.`)}>Submit</button>
        </>
      )}
      {can.has(`${perm}.edit`) && row.status === "draft" && (
        <button className="btn ghost danger" disabled={busy} onClick={() => void call("", { method: "DELETE" }, `${id} deleted.`)}>Delete</button>
      )}
      {row.status === "in_review" && can.has(`${perm}.review`) && (
        <button className="btn ghost" onClick={() => setDeciding("return")}>Return</button>
      )}
      {row.status === "in_review" && can.has(`${perm}.approve`) && (
        <>
          <button className="btn ghost" onClick={() => setDeciding("approve")}>Approve</button>
          <button className="btn ghost danger" onClick={() => setDeciding("reject")}>Reject</button>
        </>
      )}
      {deciding && (
        <Confirm
          title={`${deciding[0].toUpperCase()}${deciding.slice(1)} ${id}`}
          confirm={deciding[0].toUpperCase() + deciding.slice(1)}
          danger={deciding === "reject"}
          busy={busy}
          disabled={deciding !== "approve" && !note.trim()}
          onClose={() => setDeciding("")}
          onConfirm={() => void call("/decision", json({ ...guard, decision: deciding, note }), `${id} ${deciding === "return" ? "returned for changes" : deciding === "approve" ? "approved" : "rejected"}.`)}
        >
          <div className="field">
            <label htmlFor="td-note">{deciding === "approve" ? "Note (optional)" : "Note (required)"}</label>
            <textarea id="td-note" className="textarea" rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
          </div>
        </Confirm>
      )}
    </div>
  );
}

function ScenarioForm({
  project, approved, initial, onClose, onDone,
}: {
  project: string; approved: RecordItem[]; initial: Scenario | null; onClose: () => void; onDone: (m: string) => void;
}) {
  // The list may still be loading when the form opens; until a choice is made, the first one applies.
  const [picked, setRequirementId] = useState(initial?.requirement_id ?? "");
  const requirementId = picked || (approved[0]?.requirement_id ?? "");
  const [title, setTitle] = useState(initial?.title ?? "");
  const [objective, setObjective] = useState(initial?.objective ?? "");
  const [kind, setKind] = useState(initial?.kind ?? "functional");
  const [priority, setPriority] = useState(initial?.priority ?? "medium");
  const [refs, setRefs] = useState<string[]>(initial?.criterion_refs ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const criteria = approved.find((r) => r.requirement_id === requirementId)?.template?.criteria ?? [];
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const body = { title: title.trim(), objective, kind, priority, criterion_refs: refs };
      if (initial) await api(inProject(`${BASE}/scenarios/${initial.scenario_id}`, project), json({ ...body, version: initial.version, sequence: initial.sequence }, "PUT"));
      else await api(inProject(`${BASE}/scenarios`, project), json({ ...body, requirement_id: requirementId }));
      onDone(initial ? `${initial.scenario_id} saved.` : "Scenario created as a draft.");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Confirm title={initial ? `Edit ${initial.scenario_id}` : "New test scenario"} confirm="Save" busy={busy} disabled={!title.trim() || !requirementId} onConfirm={() => void submit()} onClose={onClose}>
      <div className="stack-v gap-sm">
        <div className="field">
          <label htmlFor="ts-req">Approved requirement</label>
          <select id="ts-req" className="select" disabled={!!initial} value={requirementId} onChange={(e) => { setRequirementId(e.target.value); setRefs([]); }}>
            {approved.map((r) => <option key={r.requirement_id} value={r.requirement_id}>{r.requirement_id} · {r.title}</option>)}
          </select>
        </div>
        <div className="field"><label htmlFor="ts-title">Title</label><input id="ts-title" className="input" value={title} onChange={(e) => setTitle(e.target.value)} /></div>
        <div className="field"><label htmlFor="ts-obj">Objective</label><textarea id="ts-obj" className="textarea" rows={2} value={objective} onChange={(e) => setObjective(e.target.value)} /></div>
        <div className="row gap-sm">
          <div className="field"><label htmlFor="ts-kind">Kind</label>
            <select id="ts-kind" className="select" value={kind} onChange={(e) => setKind(e.target.value)}>
              {["functional", "negative", "boundary", "security", "performance", "accessibility", "regression"].map((k) => <option key={k}>{k}</option>)}
            </select></div>
          <div className="field"><label htmlFor="ts-pri">Priority</label>
            <select id="ts-pri" className="select" value={priority} onChange={(e) => setPriority(e.target.value)}>
              {["high", "medium", "low"].map((k) => <option key={k}>{k}</option>)}
            </select></div>
        </div>
        <fieldset style={{ border: 0, padding: 0 }}>
          <legend className="ch">Acceptance criteria covered</legend>
          {criteria.length === 0 ? <p className="meta">This requirement has no structured acceptance criteria to map.</p> : criteria.map((c) => (
            <label key={c.ref} className="row gap-sm">
              <input type="checkbox" checked={refs.includes(c.ref)} onChange={(e) => setRefs(e.target.checked ? [...refs, c.ref] : refs.filter((x) => x !== c.ref))} />
              {c.ref} · {c.title || c.then}
            </label>
          ))}
        </fieldset>
        {error && <Note tone="bad" role="alert">{error}</Note>}
      </div>
    </Confirm>
  );
}

function CaseForm({
  project, scenarios, initial, onClose, onDone,
}: {
  project: string; scenarios: Scenario[]; initial: TestCase | null; onClose: () => void; onDone: (m: string) => void;
}) {
  const [picked, setScenarioId] = useState(initial?.scenario_id ?? "");
  const scenarioId = picked || (scenarios[0]?.scenario_id ?? "");
  const [title, setTitle] = useState(initial?.title ?? "");
  const [pre, setPre] = useState((initial?.preconditions ?? []).join("\n"));
  const [steps, setSteps] = useState<Step[]>(initial?.steps ?? [{ action: "", expected: "" }]);
  const [data, setData] = useState(initial?.test_data ?? "");
  const [expected, setExpected] = useState(initial?.expected_result ?? "");
  const [automation, setAutomation] = useState(initial?.automation ?? "manual");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const scenario = scenarios.find((s) => s.scenario_id === scenarioId);
  const refs = initial?.criterion_refs ?? scenario?.criterion_refs ?? [];
  const ready = title.trim() && expected.trim() && steps.length > 0 && steps.every((s) => s.action.trim()) && scenarioId;
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const body = {
        title: title.trim(), preconditions: pre.split("\n").map((l) => l.trim()).filter(Boolean),
        steps: steps.map((s) => ({ action: s.action.trim(), expected: s.expected.trim() })),
        test_data: data, expected_result: expected.trim(), automation, criterion_refs: refs,
      };
      if (initial) await api(inProject(`${BASE}/cases/${initial.case_id}`, project), json({ ...body, version: initial.version, sequence: initial.sequence }, "PUT"));
      else await api(inProject(`${BASE}/cases`, project), json({ ...body, scenario_id: scenarioId }));
      onDone(initial ? `${initial.case_id} saved.` : "Test case created as a draft.");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Confirm title={initial ? `Edit ${initial.case_id}` : "New test case"} confirm="Save" busy={busy} disabled={!ready} onConfirm={() => void submit()} onClose={onClose}>
      <div className="stack-v gap-sm">
        <div className="field"><label htmlFor="tc-scn">Scenario</label>
          <select id="tc-scn" className="select" disabled={!!initial} value={scenarioId} onChange={(e) => setScenarioId(e.target.value)}>
            {scenarios.map((s) => <option key={s.scenario_id} value={s.scenario_id}>{s.scenario_id} · {s.title}</option>)}
          </select></div>
        <div className="field"><label htmlFor="tc-title">Title</label><input id="tc-title" className="input" value={title} onChange={(e) => setTitle(e.target.value)} /></div>
        <div className="field"><label htmlFor="tc-pre">Preconditions (one per line)</label><textarea id="tc-pre" className="textarea" rows={2} value={pre} onChange={(e) => setPre(e.target.value)} /></div>
        <div className="stack-v gap-sm">
          <span className="ch">Steps</span>
          {steps.map((s, i) => (
            <div className="row gap-sm" key={i}>
              <input className="input" aria-label={`Step ${i + 1} action`} placeholder="Action" value={s.action} onChange={(e) => setSteps(steps.map((x, j) => (j === i ? { ...x, action: e.target.value } : x)))} />
              <input className="input" aria-label={`Step ${i + 1} expected`} placeholder="Expected" value={s.expected} onChange={(e) => setSteps(steps.map((x, j) => (j === i ? { ...x, expected: e.target.value } : x)))} />
              <button type="button" className="btn ghost" aria-label={`Remove step ${i + 1}`} disabled={steps.length === 1} onClick={() => setSteps(steps.filter((_, j) => j !== i))}>×</button>
            </div>
          ))}
          <div><button type="button" className="btn sm" onClick={() => setSteps([...steps, { action: "", expected: "" }])}><Plus aria-hidden /> Add step</button></div>
        </div>
        <div className="field"><label htmlFor="tc-data">Test data</label><textarea id="tc-data" className="textarea" rows={2} value={data} onChange={(e) => setData(e.target.value)} /></div>
        <div className="field"><label htmlFor="tc-exp">Expected result</label><textarea id="tc-exp" className="textarea" rows={2} value={expected} onChange={(e) => setExpected(e.target.value)} /></div>
        <div className="field"><label htmlFor="tc-auto">Automation</label>
          <select id="tc-auto" className="select" value={automation} onChange={(e) => setAutomation(e.target.value)}>
            {["manual", "candidate", "automated"].map((k) => <option key={k}>{k}</option>)}
          </select></div>
        <p className="meta">Covers: <Refs refs={refs} /></p>
        {error && <Note tone="bad" role="alert">{error}</Note>}
      </div>
    </Confirm>
  );
}

function Authoring({ kind, project, can, filter }: { kind: "scenarios" | "cases"; project: string; can: Set<string>; filter?: (status: string) => boolean }) {
  const scenarios = useList<Scenario>(`${BASE}/scenarios`, project);
  const cases = useList<TestCase>(`${BASE}/cases`, project);
  const [approved, setApproved] = useState<RecordItem[]>([]);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [form, setForm] = useState<"" | "new" | { edit: Scenario | TestCase }>("");
  const perm = kind === "scenarios" ? "test_scenarios.edit" : "test_cases.edit";
  useEffect(() => {
    if (kind !== "scenarios" || !can.has("requirements.read")) return;
    api<RecordItem[]>(inProject("/requirements?approved=true", project)).then(setApproved).catch(() => setApproved([]));
  }, [kind, project, can]);
  const reload = (m: string) => { setForm(""); setError(""); setNotice(m); scenarios.load(); cases.load(); };
  const list = kind === "scenarios" ? scenarios : cases;
  const rows = ((list.rows ?? []) as (Scenario | TestCase)[]).filter((r) => !filter || filter(r.status));
  const idOf = (r: Scenario | TestCase) => ("scenario_id" in r && kind === "scenarios" ? (r as Scenario).scenario_id : (r as TestCase).case_id);
  return (
    <>
      {notice && <Note role="status">{notice}</Note>}
      {error && <Note tone="bad" role="alert">{error}</Note>}
      <Failure error={list.error} retry={list.load} />
      <Panel
        title={`${kind === "scenarios" ? "Test scenarios" : "Test cases"}${list.rows ? ` (${rows.length})` : ""}`}
        icon={kind === "scenarios" ? TestTube2 : FlaskConical}
        actions={can.has(perm) && !filter ? <button className="btn primary" onClick={() => setForm("new")}><Plus aria-hidden /> New {kind === "scenarios" ? "scenario" : "case"}</button> : undefined}
        bodyClass="panel-b flush"
      >
        {list.rows === null && !list.error ? <Spinner label="Loading" /> : rows.length === 0 && list.rows ? (
          <Empty title="Nothing here yet">
            {kind === "scenarios" ? "Scenarios are designed from approved requirements." : "Cases are written under a scenario."}
          </Empty>
        ) : (
          <div className="tbl-wrap">
            <table className="tbl">
              <caption className="sr-only">{kind}</caption>
              <thead><tr><th>ID</th><th>Title</th><th>Requirement</th><th>Criteria</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={idOf(r)}>
                    <td>{idOf(r)}{"scenario_id" in r && kind === "cases" && <div className="meta">{(r as TestCase).scenario_id}</div>}</td>
                    <td><b>{r.title}</b>{r.review_note && <div className="meta">Reviewer: {r.review_note}</div>}</td>
                    <td>{r.requirement_id}</td>
                    <td><Refs refs={r.criterion_refs} /></td>
                    <td><Status value={r.status} /></td>
                    <td>
                      <Actions kind={kind} id={idOf(r)} row={r} can={can} project={project} onDone={reload} onError={setError} onEdit={() => setForm({ edit: r })} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {form && kind === "scenarios" && (
        <ScenarioForm project={project} approved={approved} initial={form === "new" ? null : (form.edit as Scenario)} onClose={() => setForm("")} onDone={reload} />
      )}
      {form && kind === "cases" && (
        <CaseForm project={project} scenarios={scenarios.rows ?? []} initial={form === "new" ? null : (form.edit as TestCase)} onClose={() => setForm("")} onDone={reload} />
      )}
    </>
  );
}

function Coverage({ project }: { project: string }) {
  const [data, setData] = useState<Coverage | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    setError("");
    api<Coverage>(inProject(`${BASE}/coverage`, project)).then(setData).catch((e) => { setData(null); setError(errorMessage(e)); });
  }, [project]);
  useEffect(load, [load]);
  return (
    <>
      <Failure error={error} retry={load} />
      {!data && !error && <Spinner label="Computing coverage" />}
      {data && (
        <>
          <div className="metrics" role="region" aria-label="Coverage metrics">
            {[
              ["Approved requirements", String(data.requirements)],
              ["Acceptance criteria", String(data.criteria)],
              ["Criteria with a case", pct(data.covered_by_case)],
              ["Criteria with an approved case", pct(data.covered_by_approved_case)],
            ].map(([k, v]) => (
              <div className="metric" key={k}><span className="m-k">{k}</span><span className="m-v">{v}</span></div>
            ))}
          </div>
          <p className="meta">{data.basis}</p>
          {data.without_template.length > 0 && <Note tone="warn">{data.without_template.length} approved requirement(s) predate the standardized template and have no criteria to cover: {data.without_template.join(", ")}.</Note>}
          <Panel title={`Gaps (${data.uncovered.length})`} icon={ShieldCheck}>
            {data.uncovered.length === 0 ? <p className="t2">Every criterion has at least one test case.</p> : (
              <ul className="act-list">{data.uncovered.map((u) => <li key={u.requirement_id + u.criterion}><div className="grow"><p className="act-t">{u.requirement_id} · {u.criterion}</p><p className="meta">No test case names this criterion.</p></div></li>)}</ul>
            )}
          </Panel>
        </>
      )}
    </>
  );
}

function TraceTable({ project, criteriaFirst, canExport }: { project: string; criteriaFirst: boolean; canExport: boolean }) {
  const t = useList<Trace>(`${BASE}/traceability`, project);
  const [error, setError] = useState("");
  const download = async () => {
    try {
      const res = await fetch("/api" + inProject(`${BASE}/traceability/export`, project), { credentials: "same-origin" });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? "The export failed.");
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = "traceability.csv";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(errorMessage(e));
    }
  };
  const rows = t.rows ?? [];
  return (
    <>
      <Failure error={t.error || error} retry={t.load} />
      <Panel
        title={criteriaFirst ? "Acceptance criteria and their tests" : "Requirement to test traceability"}
        icon={GitBranch}
        actions={canExport ? <button className="btn" onClick={() => void download()}><Download aria-hidden /> Export CSV</button> : undefined}
        bodyClass="panel-b flush"
      >
        {t.rows === null && !t.error ? <Spinner label="Loading" /> : rows.length === 0 ? <Empty title="No approved requirements">Traceability starts from approved requirements.</Empty> : (
          <div className="tbl-wrap">
            <table className="tbl">
              <caption className="sr-only">Traceability</caption>
              <thead><tr><th>Requirement</th><th>Criterion</th><th>Scenarios</th><th>Cases</th><th>Verified</th></tr></thead>
              <tbody>
                {rows.flatMap((r) =>
                  (r.criteria.length ? r.criteria : [null]).map((c, i) => (
                    <tr key={r.requirement_id + (c?.ref ?? i)}>
                      <td>{(i === 0 || criteriaFirst) && <><b>{r.requirement_id}</b><div className="meta">{r.title}</div></>}</td>
                      <td>{c ? `${c.ref}${c.title ? " · " + c.title : ""}` : <span className="meta">{r.has_template ? "No criteria" : "No structured criteria"}</span>}</td>
                      <td>{c?.scenarios.map((s) => s.id).join(", ") || <span className="meta">None</span>}</td>
                      <td>{c?.cases.map((s) => s.id).join(", ") || <span className="meta">None</span>}</td>
                      <td>{c ? (c.has_approved_case ? "Approved case" : c.has_case ? "Case in progress" : "Not covered") : ""}</td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </>
  );
}

const TITLES: Record<TestPanel, [string, string]> = {
  scenarios: ["Test scenarios", "Scenarios designed from approved requirements, with the acceptance criteria each covers."],
  cases: ["Test cases", "Cases with steps and expected results, written under an approved or draft scenario."],
  coverage: ["Coverage and gaps", "Which acceptance criteria have test cases, computed from the data, never stored."],
  trace: ["Traceability", "Requirement to criterion to scenario to case."],
  ac: ["Acceptance criteria", "Each criterion with the scenarios and cases that cover it."],
  submit: ["Submit for review", "Your drafts. Submitting locks an item until it is decided."],
  tests: ["Test artifacts", "Scenarios and cases you may read."],
  review: ["Test artifacts for review", "Scenarios and cases waiting for a decision."],
};

/** Test design pages. Authoring is manual: model generation of scenarios and cases is not built. */
export function TestDesign({ me, panel, held }: { me: AccessMe; panel: TestPanel; held: Set<string> }) {
  const options = useMemo(() => projectsWith(me, REQUIRED[panel]), [me, panel]);
  const [project, setProject] = useState(options[0]?.project_id ?? "");
  useEffect(() => setProject((p) => (options.some((o) => o.project_id === p) ? p : options[0]?.project_id ?? "")), [options]);
  const can = useMemo(() => new Set(me.capabilities.projects.find((p) => p.project_id === project)?.permissions ?? []), [me, project]);
  const [title, description] = TITLES[panel];
  void held;
  return (
    <>
      <PageHeader title={title} description={description} />
      {(panel === "scenarios" || panel === "cases") && (
        <Note>Writing scenarios and cases with a model is planned and is not available. They are written here by hand.</Note>
      )}
      {options.length === 0 ? (
        <Empty title="No project to show">None of your projects grants the permission this page needs.</Empty>
      ) : (
        <>
          <ProjectBar options={options} value={project} onChange={setProject} />
          {project && panel === "scenarios" && <Authoring key={project} kind="scenarios" project={project} can={can} />}
          {project && panel === "cases" && <Authoring key={project} kind="cases" project={project} can={can} />}
          {project && panel === "submit" && (
            <>
              <Authoring key={project + "s"} kind="scenarios" project={project} can={can} filter={(s) => s === "draft" || s === "rejected"} />
              <Authoring key={project + "c"} kind="cases" project={project} can={can} filter={(s) => s === "draft" || s === "rejected"} />
            </>
          )}
          {project && panel === "review" && (
            <>
              <Authoring key={project + "rs"} kind="scenarios" project={project} can={can} filter={(s) => s === "in_review"} />
              <Authoring key={project + "rc"} kind="cases" project={project} can={can} filter={(s) => s === "in_review"} />
            </>
          )}
          {project && panel === "tests" && (
            <>
              <Authoring key={project + "ts"} kind="scenarios" project={project} can={can} />
              <Authoring key={project + "tc"} kind="cases" project={project} can={can} />
            </>
          )}
          {project && panel === "coverage" && <Coverage key={project} project={project} />}
          {project && (panel === "trace" || panel === "ac") && (
            <TraceTable key={project + panel} project={project} criteriaFirst={panel === "ac"} canExport={can.has("reports.export")} />
          )}
        </>
      )}
    </>
  );
}
