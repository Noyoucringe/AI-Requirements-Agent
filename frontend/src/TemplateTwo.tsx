import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import {
  api,
  errorMessage,
  type Checklist,
  type Entry,
  type NonFunctional,
  type Sections,
  type SignOff,
} from "./api";
import { Note, Spinner } from "./ui";

const NFR_CATEGORIES = [
  "Performance",
  "Security & Privacy",
  "Availability & Reliability",
  "Accessibility & Usability",
  "Compatibility",
  "Scalability",
  "Audit / Logging",
  "Compliance / Retention",
];
const TEST_TYPES = ["Functional", "API", "Integration", "UI", "Security", "Performance", "Accessibility", "Regression"];
const SIGN_OFF_ROLES = ["Business Owner / Product Owner", "Business Analyst", "Development Lead / Architect", "QA Lead"];
const DATA_FIELDS: [keyof Sections["data"], string][] = [
  ["data_fields", "Data fields / data dictionary"],
  ["data_source", "Data source / destination"],
  ["integration", "Integration / interface"],
  ["roles_permissions", "Roles and permissions"],
  ["sensitive_data", "Sensitive / personal data"],
  ["audit_trail", "Audit trail"],
];
const QA_FIELDS: [keyof Omit<Sections["qa"], "test_types">, string][] = [
  ["test_data", "Test data requirements"],
  ["test_environment", "Test environment"],
  ["automation", "Automation considerations"],
  ["definition_of_done", "Definition of done"],
];
const OPEN_TYPES: Record<string, string> = { dependency: "Dependency", risk: "Risk", open_question: "Open question" };

/** A value written by a person is stated; an emptied field returns to unknown. */
const entry = (value: string, note = ""): Entry => ({ value, state: value.trim() ? "stated" : "tbd", note });

function Sec({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <details className="dsec tpl-sec" open>
      <summary className="dsec-h">
        <span className="tpl-n">§{n}</span>
        {title}
      </summary>
      <div className="tpl-body">{children}</div>
    </details>
  );
}

/** The sections added by template 2.0, read-only. Unknown stays visibly unknown. */
export function SectionsView({ sections }: { sections: Sections }) {
  const none = <p className="meta">None recorded.</p>;
  const known = (e: Entry) => (e.value ? <span className="tpl-v">{e.value}</span> : <span className="meta">Not recorded</span>);
  return (
    <div className="tpl" data-testid="template-two">
      <p className="meta">
        Template 2.0 · written by people, not generated. Sign-off rows are a record and do not approve the requirement.
      </p>
      <Sec n={6} title="Business and validation rules">
        {sections.rules.length === 0 ? none : (
          <ul className="act-list">
            {sections.rules.map((r) => (
              <li key={r.ref}>
                <div className="grow">
                  <p className="act-t">{r.ref} · {r.rule}</p>
                  <p className="meta">{[r.behaviour, r.owner && `Owner: ${r.owner}`].filter(Boolean).join(" · ")}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Sec>
      <Sec n={7} title="Exception, negative and boundary scenarios">
        {sections.exceptions.length === 0 ? none : (
          <ul className="act-list">
            {sections.exceptions.map((x, i) => (
              <li key={i}>
                <div className="grow">
                  <p className="act-t">{x.scenario}{x.criterion_ref && ` (${x.criterion_ref})`}</p>
                  <p className="meta">{[x.condition, x.response && `Expected: ${x.response}`].filter(Boolean).join(" · ")}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Sec>
      <Sec n={8} title="Non-functional requirements">
        {sections.nfrs.length === 0 ? none : (
          <ul className="act-list">
            {sections.nfrs.map((x) => (
              <li key={x.category}>
                <div className="grow">
                  <p className="act-t">{x.category} · {x.applicable === "yes" ? "Applies" : x.applicable === "no" ? "Does not apply" : "Not decided"}</p>
                  <p className="meta">{[x.target, x.measurement, x.rationale].filter(Boolean).join(" · ")}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Sec>
      <Sec n={9} title="Data, integration and permissions">
        {DATA_FIELDS.map(([k, label]) => (
          <div className="tpl-field" key={k}>
            <span className="tpl-k">{label}</span>
            {known(sections.data[k])}
          </div>
        ))}
      </Sec>
      <Sec n={10} title="Dependencies, risks and open questions">
        {sections.open_items.length === 0 ? none : (
          <ul className="act-list">
            {sections.open_items.map((x, i) => (
              <li key={i}>
                <div className="grow">
                  <p className="act-t">{OPEN_TYPES[x.type]} · {x.description}</p>
                  <p className="meta">{[x.owner && `Owner: ${x.owner}`, x.status, x.due && `Due ${x.due}`].filter(Boolean).join(" · ") || "No owner or date"}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Sec>
      <Sec n={11} title="QA and testability notes">
        {QA_FIELDS.map(([k, label]) => (
          <div className="tpl-field" key={k}>
            <span className="tpl-k">{label}</span>
            {known(sections.qa[k])}
          </div>
        ))}
        <div className="tpl-field">
          <span className="tpl-k">Test types</span>
          {sections.qa.test_types.length ? <span className="tpl-v">{sections.qa.test_types.join(", ")}</span> : <span className="meta">Not recorded</span>}
        </div>
      </Sec>
      <Sec n={12} title="Review sign-off record">
        {sections.sign_offs.length === 0 ? none : (
          <ul className="act-list">
            {sections.sign_offs.map((x, i) => (
              <li key={i}>
                <div className="grow">
                  <p className="act-t">{x.role} · {x.decision.replaceAll("_", " ")}</p>
                  <p className="meta">{[x.name, x.date, x.comments].filter(Boolean).join(" · ")}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Sec>
    </div>
  );
}

function Rows<T>({
  rows,
  onChange,
  blank,
  add,
  render,
}: {
  rows: T[];
  onChange: (rows: T[]) => void;
  blank: T;
  add: string;
  render: (row: T, set: (patch: Partial<T>) => void, i: number) => React.ReactNode;
}) {
  return (
    <div className="stack-v gap-sm">
      {rows.map((row, i) => (
        <div className="row gap-sm" key={i} style={{ alignItems: "flex-start", flexWrap: "wrap" }}>
          {render(row, (patch) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r))), i)}
          <button type="button" className="btn ghost" aria-label={`Remove row ${i + 1}`} onClick={() => onChange(rows.filter((_, j) => j !== i))}>
            <Trash2 aria-hidden />
          </button>
        </div>
      ))}
      <div>
        <button type="button" className="btn sm" onClick={() => onChange([...rows, { ...blank }])}>
          <Plus aria-hidden /> {add}
        </button>
      </div>
    </div>
  );
}

const input = (label: string, value: string, onChange: (v: string) => void, wide = false) => (
  <input
    className="input"
    style={{ flex: wide ? "2 1 260px" : "1 1 160px" }}
    aria-label={label}
    placeholder={label}
    value={value}
    onChange={(e) => onChange(e.target.value)}
  />
);

/** Edits sections 6 to 12. Nothing is filled in for the author; a blank field is unknown. */
export function SectionsEditor({
  value,
  onChange,
  criterionRefs,
}: {
  value: Sections;
  onChange: (s: Sections) => void;
  criterionRefs: string[];
}) {
  const patch = (part: Partial<Sections>) => onChange({ ...value, ...part });
  const nfr = (category: string): NonFunctional =>
    value.nfrs.find((r) => r.category === category) ?? { category, target: "", measurement: "", applicable: "tbd", rationale: "" };
  const setNfr = (category: string, part: Partial<NonFunctional>) => {
    const next = { ...nfr(category), ...part };
    const empty = next.applicable === "tbd" && !next.target && !next.measurement && !next.rationale;
    patch({ nfrs: [...value.nfrs.filter((r) => r.category !== category), ...(empty ? [] : [next])] });
  };
  const signOff = (role: string): SignOff =>
    value.sign_offs.find((r) => r.role === role) ?? { role, name: "", decision: "pending", comments: "", date: "" };
  const setSignOff = (role: string, part: Partial<SignOff>) => {
    const next = { ...signOff(role), ...part };
    const empty = next.decision === "pending" && !next.name && !next.comments && !next.date;
    patch({ sign_offs: [...value.sign_offs.filter((r) => r.role !== role), ...(empty ? [] : [next])] });
  };
  return (
    <div className="tpl stack-v gap-sm" data-testid="template-two-editor">
      <Sec n={6} title="Business and validation rules">
        <Rows
          rows={value.rules}
          onChange={(rules) => patch({ rules })}
          blank={{ ref: "", rule: "", behaviour: "", owner: "" }}
          add="Add rule"
          render={(r, set, i) => (
            <>
              {input("Rule ID", r.ref, (v) => set({ ref: v }))}
              {input("Rule", r.rule, (v) => set({ rule: v }), true)}
              {input("Expected system behaviour", r.behaviour, (v) => set({ behaviour: v }), true)}
              {input("Source / owner", r.owner, (v) => set({ owner: v }))}
              <span className="sr-only">Rule {i + 1}</span>
            </>
          )}
        />
      </Sec>
      <Sec n={7} title="Exception, negative and boundary scenarios">
        <Rows
          rows={value.exceptions}
          onChange={(exceptions) => patch({ exceptions })}
          blank={{ scenario: "", condition: "", response: "", criterion_ref: "" }}
          add="Add scenario"
          render={(x, set) => (
            <>
              {input("Scenario", x.scenario, (v) => set({ scenario: v }))}
              {input("Condition or input", x.condition, (v) => set({ condition: v }), true)}
              {input("Expected system response", x.response, (v) => set({ response: v }), true)}
              <select className="select" style={{ flex: "0 1 130px" }} aria-label="Acceptance criterion" value={x.criterion_ref} onChange={(e) => set({ criterion_ref: e.target.value })}>
                <option value="">No criterion</option>
                {criterionRefs.map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </select>
            </>
          )}
        />
      </Sec>
      <Sec n={8} title="Non-functional requirements">
        <div className="stack-v gap-sm">
          {NFR_CATEGORIES.map((c) => {
            const r = nfr(c);
            return (
              <div className="row gap-sm" key={c} style={{ alignItems: "flex-start", flexWrap: "wrap" }}>
                <b style={{ flex: "0 0 190px" }}>{c}</b>
                <select className="select" style={{ flex: "0 1 130px" }} aria-label={`${c} applicable`} value={r.applicable} onChange={(e) => setNfr(c, { applicable: e.target.value as NonFunctional["applicable"] })}>
                  <option value="tbd">Not decided</option>
                  <option value="yes">Applies</option>
                  <option value="no">Does not apply</option>
                </select>
                {input(`${c} target`, r.target, (v) => setNfr(c, { target: v }), true)}
                {input(`${c} measurement`, r.measurement, (v) => setNfr(c, { measurement: v }), true)}
                {input(`${c} rationale`, r.rationale, (v) => setNfr(c, { rationale: v }))}
              </div>
            );
          })}
        </div>
      </Sec>
      <Sec n={9} title="Data, integration and permissions">
        <div className="stack-v gap-sm">
          {DATA_FIELDS.map(([k, label]) => (
            <div className="field" key={k}>
              <label htmlFor={`d-${k}`}>{label}</label>
              <textarea id={`d-${k}`} className="textarea" rows={2} value={value.data[k].value} onChange={(e) => patch({ data: { ...value.data, [k]: entry(e.target.value) } })} />
            </div>
          ))}
        </div>
      </Sec>
      <Sec n={10} title="Dependencies, risks and open questions">
        <Rows
          rows={value.open_items}
          onChange={(open_items) => patch({ open_items })}
          blank={{ type: "open_question" as const, description: "", owner: "", status: "", due: "" }}
          add="Add item"
          render={(x, set) => (
            <>
              <select className="select" style={{ flex: "0 1 150px" }} aria-label="Type" value={x.type} onChange={(e) => set({ type: e.target.value as typeof x.type })}>
                {Object.entries(OPEN_TYPES).map(([k, l]) => (
                  <option key={k} value={k}>{l}</option>
                ))}
              </select>
              {input("Description or question", x.description, (v) => set({ description: v }), true)}
              {input("Owner", x.owner, (v) => set({ owner: v }))}
              {input("Status", x.status, (v) => set({ status: v }))}
              {input("Due date", x.due, (v) => set({ due: v }))}
            </>
          )}
        />
      </Sec>
      <Sec n={11} title="QA and testability notes">
        <div className="stack-v gap-sm">
          {QA_FIELDS.map(([k, label]) => (
            <div className="field" key={k}>
              <label htmlFor={`q-${k}`}>{label}</label>
              <textarea id={`q-${k}`} className="textarea" rows={2} value={value.qa[k].value} onChange={(e) => patch({ qa: { ...value.qa, [k]: entry(e.target.value) } })} />
            </div>
          ))}
          <fieldset style={{ border: 0, padding: 0 }}>
            <legend className="ch">Test types</legend>
            <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
              {TEST_TYPES.map((t) => (
                <label key={t} className="row gap-sm">
                  <input
                    type="checkbox"
                    checked={value.qa.test_types.includes(t)}
                    onChange={(e) =>
                      patch({ qa: { ...value.qa, test_types: e.target.checked ? [...value.qa.test_types, t] : value.qa.test_types.filter((x) => x !== t) } })
                    }
                  />
                  {t}
                </label>
              ))}
            </div>
          </fieldset>
          <p className="meta">Traceability is computed from test design and is not typed here.</p>
        </div>
      </Sec>
      <Sec n={12} title="Review sign-off record">
        <p className="meta">A record of who said what. It does not approve the requirement; only the review decision does.</p>
        <div className="stack-v gap-sm">
          {SIGN_OFF_ROLES.map((role) => {
            const r = signOff(role);
            return (
              <div className="row gap-sm" key={role} style={{ alignItems: "flex-start", flexWrap: "wrap" }}>
                <b style={{ flex: "0 0 230px" }}>{role}</b>
                {input(`${role} name`, r.name, (v) => setSignOff(role, { name: v }))}
                <select className="select" style={{ flex: "0 1 170px" }} aria-label={`${role} decision`} value={r.decision} onChange={(e) => setSignOff(role, { decision: e.target.value as SignOff["decision"] })}>
                  <option value="pending">Pending</option>
                  <option value="approved">Approved</option>
                  <option value="changes_requested">Changes requested</option>
                  <option value="rejected">Rejected</option>
                </select>
                {input(`${role} comments`, r.comments, (v) => setSignOff(role, { comments: v }), true)}
                {input(`${role} date`, r.date, (v) => setSignOff(role, { date: v }))}
              </div>
            );
          })}
        </div>
      </Sec>
    </div>
  );
}

const STATE_TEXT = { met: "Met", not_met: "Not met", unknown: "Unknown" } as const;

/** Section 14: computed from what is recorded. "Unknown" means a person has to judge. */
export function AuthoringChecklist({ path }: { path: string }) {
  const [data, setData] = useState<Checklist | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api<Checklist>(path)
      .then((d) => live && setData(d))
      .catch((e) => live && setError(errorMessage(e)));
    return () => {
      live = false;
    };
  }, [path]);
  if (error)
    return (
      <Note tone="bad" role="alert">
        {error}
      </Note>
    );
  if (!data) return <Spinner label="Computing checklist" />;
  if (!data.available) return <p className="meta">{data.reason}</p>;
  return (
    <ul className="act-list" aria-label="Authoring and quality checklist">
      {data.items.map((i) => (
        <li key={i.key}>
          <div className="grow">
            <p className="act-t">{i.text}</p>
            <p className="meta">{i.basis}</p>
          </div>
          <span className={"st " + (i.state === "met" ? "ok" : i.state === "not_met" ? "bad" : "")}>{STATE_TEXT[i.state]}</span>
        </li>
      ))}
    </ul>
  );
}
