import { useEffect, useState } from "react";
import {
  ArrowLeft,
  Check,
  CircleHelp,
  ClipboardCheck,
  FileText,
  History,
  ListChecks,
  Info,
  LockKeyhole,
  Pencil,
  Plus,
  Quote,
  RefreshCw,
  ScanSearch,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import {
  costAndContext,
  alignmentLabel,
  alignmentOf,
  api,
  date,
  errorMessage,
  evaluationState,
  json,
  notEvaluated,
  number,
  scoreTone,
  shortDate,
  storySentence,
  entryLabel,
  type AcceptanceCriterion,
  type BusinessContext,
  type Content,
  type Entry,
  type EventItem,
  type FieldState,
  type FunctionalRequirement,
  type Priority,
  type Provenance,
  type RecordItem,
  type Session,
  type SourceInput,
  type Template,
  type TemplateClarifications,
  type TemplateMetadata,
  type UserStory,
  type WorkflowStep,
  visibleNumber,
} from "./api";
import { ContextPicker, contextNames, useCatalog, type Context } from "./Projects";
import { inProject } from "./scope";
import { AuthoringChecklist, SectionsEditor, SectionsView } from "./TemplateTwo";
import {
  Confirm,
  Drawer,
  Empty,
  Note,
  PageHeader,
  Spinner,
  Status,
} from "./ui";

/** Rubric ceilings, matching backend/app/evaluation.py. */
const RUBRIC: Record<string, number> = {
  source_grounding: 40,
  semantic_faithfulness: 30,
  specificity: 20,
  assumption_independence: 10,
};
const label = (k: string) => k.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
type Catalog = ReturnType<typeof useCatalog>["catalog"];

function content(r: RecordItem): Content {
  return {
    title: r.title,
    description: r.description,
    acceptance_criteria: r.acceptance_criteria,
    clarification_notes: r.clarification_notes,
    // A legacy record has no template; it keeps null rather than gaining an invented one.
    template: r.template ?? null,
    // Only an upgraded requirement carries sections; a 1.0 requirement sends none.
    ...(r.sections ? { sections: r.sections } : {}),
  };
}

function Criteria({ value }: { value: Content }) {
  if (!value.acceptance_criteria.length) return <p className="meta">None recorded.</p>;
  return (
    <ol className="ac-list">
      {value.acceptance_criteria.map((c, i) => (
        <li key={i}>
          {c.description}
          <span className={"ac-k " + c.origin}>{c.origin === "explicit" ? "Explicit" : "Suggested"}</span>
        </li>
      ))}
    </ol>
  );
}

/** The five typed missing-information states, in the order the template documents them. */
const STATES: FieldState[] = ["stated", "inferred", "suggested", "tbd", "not_applicable"];
const STATE_LABEL: Record<FieldState, string> = {
  stated: "Source stated",
  inferred: "Inferred",
  suggested: "Suggested",
  tbd: "TBD",
  not_applicable: "N/A",
};
const STATE_TONE: Record<FieldState, string> = {
  stated: "ok",
  inferred: "info",
  suggested: "warn",
  tbd: "bad",
  not_applicable: "",
};
const PROVENANCE: Record<Provenance, string> = {
  source_stated: "Source stated",
  inferred: "Inferred",
  suggested: "Suggested",
};
const PRIORITIES: Priority[] = ["Must Have", "Should Have", "Could Have", "Won't Have", "TBD"];

function StateChip({ state }: { state: FieldState }) {
  return <span className={"chip " + STATE_TONE[state]}>{STATE_LABEL[state]}</span>;
}

/** One template field: its value, where it came from, and the question or reason behind a gap. */
function Field({ label, entry }: { label: string; entry: Entry }) {
  return (
    <div className="tpl-field">
      <span className="tpl-k">{label}</span>
      <span className={"tpl-v" + (entry.value ? "" : " unknown")}>{entryLabel(entry)}</span>
      <StateChip state={entry.state} />
      {entry.note && <span className="tpl-note">{entry.note}</span>}
    </div>
  );
}

function Lines({ items, empty = "Not recorded." }: { items: string[]; empty?: string }) {
  const rows = items.filter((s) => s.trim());
  if (!rows.length) return <p className="meta">{empty}</p>;
  return (
    <ul className="tpl-list">
      {rows.map((s, i) => (
        <li key={i}>{s}</li>
      ))}
    </ul>
  );
}

/** Segment references, matching the identifiers shown with the source evidence. */
function Cited({ ids }: { ids: string[] }) {
  if (!ids.length) return null;
  return <span className="tpl-note tpl-cited">Sources: {ids.join(", ")}</span>;
}

function Group({ label, items }: { label: string; items: string[] }) {
  return (
    <div className="tpl-group">
      <span className="tpl-k">{label}</span>
      <Lines items={items} />
    </div>
  );
}

function TplSection({
  n,
  title,
  open = false,
  children,
}: {
  n: number;
  title: string;
  open?: boolean;
  children: React.ReactNode;
}) {
  return (
    <details className="dsec tpl-sec" open={open}>
      <summary className="dsec-h">
        <span className="tpl-n">{n}</span>
        {title}
      </summary>
      <div className="tpl-body">{children}</div>
    </details>
  );
}

/**
 * Sections 1 to 9 of a template: its content, as opposed to the record around it.
 *
 * Every unknown field keeps its typed state on screen, so a reviewer can tell a stated value
 * from an inferred one, an AI suggestion, an open question (TBD) or a deliberate N/A.
 */
function TemplateSections({
  template,
  identity,
  open = false,
}: {
  template: Template;
  identity?: React.ReactNode;
  open?: boolean;
}) {
  const m = template.metadata;
  const b = template.business;
  const s = template.story;
  const c = template.clarifications;
  return (
    <>
      <TplSection n={1} title="Identification and metadata" open={open}>
        {identity}
        <Field label="Product" entry={m.product} />
        <Field label="Module" entry={m.module} />
        <Field label="Requirement type" entry={m.requirement_type} />
        <div className="tpl-field">
          <span className="tpl-k">Priority (MoSCoW)</span>
          <span className={"tpl-v" + (m.priority === "TBD" ? " unknown" : "")}>{m.priority}</span>
          {m.priority_note && <span className="tpl-note">{m.priority_note}</span>}
        </div>
        <Field label="Business owner" entry={m.business_owner} />
        <Field label="Business analyst" entry={m.business_analyst} />
        <Field label="Author" entry={m.author} />
        <Field label="Source reference" entry={m.source_reference} />
        <p className="meta">Template version {template.template_version}</p>
      </TplSection>
      <TplSection n={2} title="Business context">
        <Field label="Background" entry={b.background} />
        <Field label="Objective" entry={b.objective} />
        <Group label="In scope" items={b.in_scope} />
        <Group label="Out of scope" items={b.out_of_scope} />
        <Group label="Personas" items={b.personas} />
        <Group label="Assumptions" items={b.assumptions} />
      </TplSection>
      <TplSection n={3} title="User story">
        <p className="dt-desc">{storySentence(s) || "Not recorded."}</p>
        <Field label="As a" entry={s.as_a} />
        <Field label="I want to" entry={s.i_want_to} />
        <Field label="So that" entry={s.so_that} />
        <Field label="Trigger" entry={s.trigger} />
      </TplSection>
      <TplSection n={4} title="Preconditions and postconditions">
        <Group label="Preconditions" items={s.preconditions} />
        <Group label="Postconditions" items={s.postconditions} />
      </TplSection>
      <TplSection n={5} title="Functional requirements">
        {template.functional.length === 0 ? (
          <p className="meta">Not recorded.</p>
        ) : (
          <table className="tpl-table">
            <thead>
              <tr>
                <th>Ref</th>
                <th>Behaviour</th>
                <th>Priority</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {template.functional.map((f) => (
                <tr key={f.ref}>
                  <td>{f.ref}</td>
                  <td>{f.behaviour}</td>
                  <td>{f.priority}</td>
                  <td>
                    {f.notes || "—"}
                    <Cited ids={f.sources} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </TplSection>
      <TplSection n={6} title="Workflow steps">
        {template.workflow.length === 0 ? (
          <p className="meta">Not recorded.</p>
        ) : (
          <table className="tpl-table">
            <thead>
              <tr>
                <th>Step</th>
                <th>Actor action</th>
                <th>System response</th>
                <th>Next</th>
              </tr>
            </thead>
            <tbody>
              {template.workflow.map((w, i) => (
                <tr key={i}>
                  <td>{w.step}</td>
                  <td>{w.actor_action}</td>
                  <td>{w.system_response || "—"}</td>
                  <td>{w.next_step || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </TplSection>
      <TplSection n={7} title="Acceptance criteria" open={open}>
        {template.criteria.length === 0 ? (
          <p className="meta">None recorded.</p>
        ) : (
          <ol className="tpl-gwt">
            {template.criteria.map((a) => (
              <li key={a.ref}>
                <div className="tpl-gwt-h">
                  <b>{a.title || a.ref}</b>
                  <span className={"chip " + (a.provenance === "source_stated" ? "ok" : "warn")}>
                    {PROVENANCE[a.provenance]}
                  </span>
                </div>
                <p>
                  <b>Given</b> {a.given || "—"}
                </p>
                <p>
                  <b>When</b> {a.when || "—"}
                </p>
                <p>
                  <b>Then</b> {a.then || "—"}
                </p>
                {a.clarification && <p className="tpl-note">{a.clarification}</p>}
                <Cited ids={a.sources} />
              </li>
            ))}
          </ol>
        )}
      </TplSection>
      <TplSection n={8} title="Dependencies and constraints">
        <Group label="Dependencies" items={m.dependencies} />
        <Group label="Constraints" items={b.constraints} />
      </TplSection>
      <TplSection n={9} title="Clarifications and open questions">
        <Group label="Assumptions, conflicts and evidence checks" items={c.notes} />
        <Group label="Missing information" items={c.missing_information} />
        <Group label="Ambiguities" items={c.ambiguities} />
        <Group label="Unsupported claims" items={c.unsupported_claims} />
        <Group label="Questions" items={c.questions} />
        <div className="tpl-field">
          <span className="tpl-k">Assumption status</span>
          <span className="tpl-v">{c.assumption_status}</span>
        </div>
        <Field label="Clarification owner" entry={c.owner} />
      </TplSection>
    </>
  );
}

/** The standardized requirement, as twelve numbered collapsible sections. */
function Standard({
  item,
  template,
  onHistory,
}: {
  item: RecordItem;
  template: Template;
  onHistory: () => void;
}) {
  return (
    <div className="tpl">
      <TemplateSections
        template={template}
        open
        identity={
          <>
            <div className="tpl-field">
              <span className="tpl-k">Requirement ID</span>
              <span className="tpl-v">{visibleNumber(item)}</span>
              <span className="chip">v{item.version}</span>
              <span className="chip">{item.status}</span>
            </div>
            {item.created_at && (
              <div className="tpl-field">
                <span className="tpl-k">Created</span>
                <span className="tpl-v">{date(item.created_at)}</span>
                {item.updated_at && <span className="tpl-note">Updated {date(item.updated_at)}</span>}
              </div>
            )}
          </>
        }
      />
      <TplSection n={10} title="Source evidence and traceability">
        <Evidence item={item} />
      </TplSection>
      <TplSection n={11} title="Alignment assessment">
        <p className="t2">{alignmentLabel(item)}</p>
        <p className="meta">
          Alignment is evaluated against the content version it was computed for; a revision
          clears it until the requirement is reevaluated.
        </p>
      </TplSection>
      <TplSection n={12} title="Revision history">
        <p className="meta">
          Every revision keeps the template version it was written against.
        </p>
        <button type="button" className="btn sm" onClick={onHistory}>
          <History aria-hidden />
          Open revision history
        </button>
      </TplSection>
    </div>
  );
}

function EntryEdit({
  id,
  label,
  entry,
  onChange,
}: {
  id: string;
  label: string;
  entry: Entry;
  onChange: (e: Entry) => void;
}) {
  const missing = (state: FieldState) => state === "tbd" || state === "not_applicable";
  return (
    <div className="tpl-edit">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        className="input"
        value={entry.value}
        onChange={(e) => {
          const value = e.target.value;
          // An answer replaces the open question, and is not a source statement by default.
          onChange(
            value && missing(entry.state)
              ? { value, state: "inferred", note: "" }
              : { ...entry, value },
          );
        }}
      />
      <select
        className="select"
        aria-label={label + " state"}
        value={entry.state}
        onChange={(e) => {
          const state = e.target.value as FieldState;
          // TBD and N/A hold no value, and a question or reason does not outlive its state.
          if (missing(state)) onChange({ value: "", state, note: "" });
          else onChange({ ...entry, state, note: missing(entry.state) ? "" : entry.note });
        }}
      >
        {STATES.map((s) => (
          <option key={s} value={s}>
            {STATE_LABEL[s]}
          </option>
        ))}
      </select>
      <input
        className="input"
        aria-label={label + " note"}
        placeholder="Clarification question or reason"
        value={entry.note}
        onChange={(e) => onChange({ ...entry, note: e.target.value })}
      />
    </div>
  );
}

function ListEdit({
  id,
  label,
  items,
  onChange,
}: {
  id: string;
  label: string;
  items: string[];
  onChange: (v: string[]) => void;
}) {
  return (
    <div className="field">
      <label htmlFor={id}>{label} · one per line</label>
      <textarea
        id={id}
        className="textarea sm"
        value={items.join("\n")}
        onChange={(e) => onChange(e.target.value.split("\n"))}
      />
    </div>
  );
}

/**
 * Structured editing of the canonical template for a pending requirement.
 *
 * The template is what a reviewer edits; the flat acceptance criteria and clarification notes
 * stored alongside it are derived by the server, so the two cannot drift apart.
 */
function TemplateEditor({
  value,
  original,
  onChange,
}: {
  value: Template;
  original?: Template | null;
  onChange: (t: Template) => void;
}) {
  // A new row never takes the reference of a row that exists, or existed when editing began.
  const nextRef = (prefix: string, rows: { ref: string }[]) =>
    prefix +
    (Math.max(0, ...rows.map((r) => Number(r.ref.match(/\d+/)?.[0] ?? 0))) + 1);
  const patch = (part: Partial<Template>) => onChange({ ...value, ...part });
  const m = value.metadata;
  const b = value.business;
  const s = value.story;
  const c = value.clarifications;
  const meta = (part: Partial<TemplateMetadata>) => patch({ metadata: { ...m, ...part } });
  const biz = (part: Partial<BusinessContext>) => patch({ business: { ...b, ...part } });
  const story = (part: Partial<UserStory>) => patch({ story: { ...s, ...part } });
  const clar = (part: Partial<TemplateClarifications>) => patch({ clarifications: { ...c, ...part } });
  const criterion = (i: number, part: Partial<AcceptanceCriterion>) =>
    patch({ criteria: value.criteria.map((x, j) => (j === i ? { ...x, ...part } : x)) });
  const behaviour = (i: number, part: Partial<FunctionalRequirement>) =>
    patch({ functional: value.functional.map((x, j) => (j === i ? { ...x, ...part } : x)) });
  const step = (i: number, part: Partial<WorkflowStep>) =>
    patch({ workflow: value.workflow.map((x, j) => (j === i ? { ...x, ...part } : x)) });
  return (
    <div className="tpl tpl-editing">
      <TplSection n={1} title="Identification and metadata">
        <p className="meta">
          The requirement ID, status, version and project stay server-controlled and are not
          editable here.
        </p>
        <EntryEdit id="te-product" label="Product" entry={m.product} onChange={(v) => meta({ product: v })} />
        <EntryEdit id="te-module" label="Module" entry={m.module} onChange={(v) => meta({ module: v })} />
        <EntryEdit
          id="te-type"
          label="Requirement type"
          entry={m.requirement_type}
          onChange={(v) => meta({ requirement_type: v })}
        />
        <div className="tpl-edit">
          <label htmlFor="te-prio">Priority (MoSCoW)</label>
          <select
            id="te-prio"
            className="select"
            value={m.priority}
            onChange={(e) => meta({ priority: e.target.value as Priority })}
          >
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
          <input
            className="input"
            aria-label="Priority note"
            placeholder="Why this priority"
            value={m.priority_note}
            onChange={(e) => meta({ priority_note: e.target.value })}
          />
        </div>
        <EntryEdit
          id="te-owner"
          label="Business owner"
          entry={m.business_owner}
          onChange={(v) => meta({ business_owner: v })}
        />
        <EntryEdit
          id="te-analyst"
          label="Business analyst"
          entry={m.business_analyst}
          onChange={(v) => meta({ business_analyst: v })}
        />
        <EntryEdit id="te-author" label="Author" entry={m.author} onChange={(v) => meta({ author: v })} />
        <EntryEdit
          id="te-ref"
          label="Source reference"
          entry={m.source_reference}
          onChange={(v) => meta({ source_reference: v })}
        />
      </TplSection>
      <TplSection n={2} title="Business context">
        <EntryEdit
          id="te-background"
          label="Background"
          entry={b.background}
          onChange={(v) => biz({ background: v })}
        />
        <EntryEdit
          id="te-objective"
          label="Objective"
          entry={b.objective}
          onChange={(v) => biz({ objective: v })}
        />
        <ListEdit id="te-in" label="In scope" items={b.in_scope} onChange={(v) => biz({ in_scope: v })} />
        <ListEdit
          id="te-out"
          label="Out of scope"
          items={b.out_of_scope}
          onChange={(v) => biz({ out_of_scope: v })}
        />
        <ListEdit id="te-personas" label="Personas" items={b.personas} onChange={(v) => biz({ personas: v })} />
        <ListEdit
          id="te-assumptions"
          label="Assumptions"
          items={b.assumptions}
          onChange={(v) => biz({ assumptions: v })}
        />
      </TplSection>
      <TplSection n={3} title="User story">
        <EntryEdit id="te-asa" label="As a" entry={s.as_a} onChange={(v) => story({ as_a: v })} />
        <EntryEdit id="te-want" label="I want to" entry={s.i_want_to} onChange={(v) => story({ i_want_to: v })} />
        <EntryEdit id="te-sothat" label="So that" entry={s.so_that} onChange={(v) => story({ so_that: v })} />
        <EntryEdit id="te-trigger" label="Trigger" entry={s.trigger} onChange={(v) => story({ trigger: v })} />
      </TplSection>
      <TplSection n={4} title="Preconditions and postconditions">
        <ListEdit
          id="te-pre"
          label="Preconditions"
          items={s.preconditions}
          onChange={(v) => story({ preconditions: v })}
        />
        <ListEdit
          id="te-post"
          label="Postconditions"
          items={s.postconditions}
          onChange={(v) => story({ postconditions: v })}
        />
      </TplSection>
      <TplSection n={5} title="Functional requirements">
        <ul className="ac-edit">
          {value.functional.map((f, i) => (
            <li key={i} className="tpl-row">
              <span className="tpl-ref">{f.ref}</span>
              <input
                className="input"
                aria-label={"Behaviour " + (i + 1)}
                placeholder="Behaviour"
                value={f.behaviour}
                onChange={(e) => behaviour(i, { behaviour: e.target.value })}
              />
              <input
                className="input"
                aria-label={"Behaviour notes " + (i + 1)}
                placeholder="Notes"
                value={f.notes}
                onChange={(e) => behaviour(i, { notes: e.target.value })}
              />
              <select
                className="select"
                aria-label={"Behaviour priority " + (i + 1)}
                value={f.priority}
                onChange={(e) => behaviour(i, { priority: e.target.value as Priority })}
              >
                {PRIORITIES.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="iconbtn"
                aria-label={"Remove behaviour " + (i + 1)}
                onClick={() => patch({ functional: value.functional.filter((_, j) => j !== i) })}
              >
                <X />
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="linkbtn ctx-new"
          onClick={() =>
            patch({
              functional: [
                ...value.functional,
                {
                  ref: nextRef("FR-", [...value.functional, ...(original?.functional ?? [])]),
                  behaviour: "",
                  priority: "TBD",
                  notes: "",
                  sources: [],
                },
              ],
            })
          }
        >
          <Plus aria-hidden />
          Add behaviour
        </button>
      </TplSection>
      <TplSection n={6} title="Workflow steps">
        <ul className="ac-edit">
          {value.workflow.map((w, i) => (
            <li key={i} className="tpl-row">
              <span className="tpl-ref">{w.step}</span>
              <input
                className="input"
                aria-label={"Actor action " + (i + 1)}
                placeholder="Actor action"
                value={w.actor_action}
                onChange={(e) => step(i, { actor_action: e.target.value })}
              />
              <input
                className="input"
                aria-label={"System response " + (i + 1)}
                placeholder="System response"
                value={w.system_response}
                onChange={(e) => step(i, { system_response: e.target.value })}
              />
              <input
                className="input"
                aria-label={"Next step " + (i + 1)}
                placeholder="Next step"
                value={w.next_step}
                onChange={(e) => step(i, { next_step: e.target.value })}
              />
              <button
                type="button"
                className="iconbtn"
                aria-label={"Remove step " + (i + 1)}
                // Numbers stay put, so "next step" references keep their meaning.
                onClick={() => patch({ workflow: value.workflow.filter((_, j) => j !== i) })}
              >
                <X />
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="linkbtn ctx-new"
          onClick={() =>
            patch({
              workflow: [
                ...value.workflow,
                {
                  step: Math.max(0, ...value.workflow.map((w) => w.step)) + 1,
                  actor_action: "",
                  system_response: "",
                  next_step: "",
                },
              ],
            })
          }
        >
          <Plus aria-hidden />
          Add step
        </button>
      </TplSection>
      <TplSection n={7} title="Acceptance criteria" open>
        <ul className="ac-edit criteria-edit">
          {value.criteria.map((a, i) => (
            <li key={i} className="tpl-gwt-edit">
              <input
                className="input"
                aria-label={"Criterion title " + (i + 1)}
                placeholder="Title"
                value={a.title}
                onChange={(e) => criterion(i, { title: e.target.value })}
              />
              <input
                className="input"
                aria-label={"Given " + (i + 1)}
                placeholder="Given"
                value={a.given}
                onChange={(e) => criterion(i, { given: e.target.value })}
              />
              <input
                className="input"
                aria-label={"When " + (i + 1)}
                placeholder="When"
                value={a.when}
                onChange={(e) => criterion(i, { when: e.target.value })}
              />
              <input
                className="input"
                aria-label={"Then " + (i + 1)}
                placeholder="Then"
                value={a.then}
                onChange={(e) => criterion(i, { then: e.target.value })}
              />
              <input
                className="input"
                aria-label={"Criterion clarification " + (i + 1)}
                placeholder="Open question about this criterion"
                value={a.clarification}
                onChange={(e) => criterion(i, { clarification: e.target.value })}
              />
              <select
                className="select"
                aria-label={"Provenance " + (i + 1)}
                value={a.provenance}
                onChange={(e) => criterion(i, { provenance: e.target.value as Provenance })}
              >
                {(Object.keys(PROVENANCE) as Provenance[]).map((p) => (
                  <option key={p} value={p}>
                    {PROVENANCE[p]}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="iconbtn"
                aria-label={"Remove criterion " + (i + 1)}
                onClick={() => patch({ criteria: value.criteria.filter((_, j) => j !== i) })}
              >
                <X />
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="linkbtn ctx-new"
          onClick={() =>
            patch({
              criteria: [
                ...value.criteria,
                {
                  ref: nextRef("AC-", [...value.criteria, ...(original?.criteria ?? [])]),
                  title: "",
                  given: "",
                  when: "",
                  then: "",
                  sources: [],
                  provenance: "suggested",
                  clarification: "",
                },
              ],
            })
          }
        >
          <Plus aria-hidden />
          Add criterion
        </button>
      </TplSection>
      <TplSection n={8} title="Dependencies and constraints">
        <ListEdit
          id="te-deps"
          label="Dependencies"
          items={m.dependencies}
          onChange={(v) => meta({ dependencies: v })}
        />
        <ListEdit
          id="te-constraints"
          label="Constraints"
          items={b.constraints}
          onChange={(v) => biz({ constraints: v })}
        />
      </TplSection>
      <TplSection n={9} title="Clarifications and open questions">
        <ListEdit
          id="te-notes"
          label="Assumptions, conflicts and evidence checks"
          items={c.notes}
          onChange={(v) => clar({ notes: v })}
        />
        <ListEdit
          id="te-missing"
          label="Missing information"
          items={c.missing_information}
          onChange={(v) => clar({ missing_information: v })}
        />
        <ListEdit
          id="te-ambiguities"
          label="Ambiguities"
          items={c.ambiguities}
          onChange={(v) => clar({ ambiguities: v })}
        />
        <ListEdit
          id="te-unsupported"
          label="Unsupported claims"
          items={c.unsupported_claims}
          onChange={(v) => clar({ unsupported_claims: v })}
        />
        <ListEdit
          id="te-questions"
          label="Questions"
          items={c.questions}
          onChange={(v) => clar({ questions: v })}
        />
        <div className="tpl-edit">
          <label htmlFor="te-assumption-status">Assumption status</label>
          <select
            id="te-assumption-status"
            className="select"
            value={c.assumption_status}
            onChange={(e) =>
              clar({
                assumption_status: e.target.value as TemplateClarifications["assumption_status"],
              })
            }
          >
            <option value="unvalidated">Unvalidated</option>
            <option value="validated">Validated</option>
            <option value="rejected">Rejected</option>
          </select>
        </div>
        <EntryEdit
          id="te-clowner"
          label="Clarification owner"
          entry={c.owner}
          onChange={(v) => clar({ owner: v })}
        />
      </TplSection>
    </div>
  );
}

const RECHECK_FAILED =
  "The latest re-check did not complete, so the earlier result for this content is shown.";

function currentQuality(item: RecordItem) {
  const quality = item.quality_evaluation;
  return quality?.content_version === item.version && quality.evaluation_status === "evaluated"
    && quality.quality_score !== null ? quality : null;
}

const qualityLabels: Record<string,string> = {
  user_story_structure: "User story structure", clarity: "Clarity and unambiguity",
  completeness: "Completeness of requirements", acceptance_criteria_quality: "Acceptance criteria quality",
  testability: "Testability and measurability", positive_and_negative_scenarios: "Positive and negative scenarios",
  business_rules_and_validations: "Business rules and validations",
  security_and_non_functional_requirements: "Security and non-functional requirements",
  consistency: "Consistency and feasibility",
};

const qualityInterpretation: Record<string, string> = {
  Excellent: "Clear, complete, testable, and ready for development review.",
  Good: "Well-defined with a few minor gaps.",
  Average: "Understandable but requires clarification.",
  Poor: "Significant gaps in requirements and acceptance criteria.",
  "Very Poor": "Vague or incomplete and not ready for development.",
};

export function QualityBox({ item }: { item: RecordItem }) {
  const q = item.quality_evaluation;
  const current = q?.content_version === item.version;
  const status = !q ? "Unavailable" : !current ? "Stale" : q.evaluation_status;
  const score = currentQuality(item)?.quality_score ?? null;
  const tone = score === null ? "neutral" : score >= (q?.rubric_version === "3.0" ? 75 : 80) ? "strong" : score >= 60 ? "partial" : "weak";
  return (
    <section className={"score-box quality-panel " + tone} aria-label="Requirement quality">
      <h3 className="ch">Requirement quality</h3>
      <p className="meta">{status}</p>
      {score !== null && <>
        <div className="score-num"><b>{score}</b><span>/ 100</span></div>
        <div className="score-label row"><span className={"bar grow " + tone} aria-hidden>
          <i style={{width: score + "%"}} /></span><strong>{q?.classification}</strong></div>
      </>}
      {q && current && <>
        {q.rubric_version === "3.0" && q.classification && <p>{qualityInterpretation[q.classification]}</p>}
        {/* Records stored earlier carry a "Rubric total X; final Y" sentence; the score above is the only one shown. */}
        {q.explanation && !/^Rubric total \d+\/100(; final \d+\/100)?\.$/.test(q.explanation) && (
          <p className="meta">{q.explanation}</p>
        )}
        {q.last_failure && <p className="meta" role="status">{RECHECK_FAILED} {q.last_failure}</p>}
        {status === "evaluated" && <details open><summary>Rubric and findings</summary>
          <p className="meta">Rubric {q.rubric_version} · Template {q.template_version} · Content v{q.content_version}</p>
          {q.readiness && <p><b>Readiness</b> · {q.readiness}</p>}
          <dl className="quality-dimensions">{Object.entries(q.components).map(([name, c]) => <div key={name}>
            <dt>{(q.rubric_version !== "1.0" && qualityLabels[name]) || name.replaceAll("_", " ")} <strong>{c.points}/{c.maximum}</strong></dt>
            <dd><span className={"bar " + tone} aria-hidden><i style={{width: (100*c.points/c.maximum) + "%"}} /></span>{c.reason}</dd>
          </div>)}</dl>
          {Object.entries({
            "Strengths": q.strengths ?? [], "Gaps": q.gaps ?? [],
            "Missing scenarios": q.missing_scenarios ?? [], "Assumptions": q.assumptions ?? [],
            "Stakeholder questions": q.stakeholder_questions ?? [],
            "Score caps": q.score_caps.map(c => c.limit + " · " + c.reason),
            "Missing information": q.missing_information, "Ambiguities": q.ambiguities,
            "Testability gaps": q.testability_findings, "Recommendations": q.recommendations,
          }).map(([label, lines]) => lines.length > 0 && <div key={label}><b>{label}</b>
            <ul>{lines.map((line,i) => <li key={i}>{line}</li>)}</ul></div>)}
          {q.improved_user_story && <section className="quality-draft"><h4>Suggested revision</h4>
            <strong>User story</strong><p>{q.improved_user_story}</p>
            {!!q.improved_acceptance_criteria?.length && <><strong>Acceptance criteria</strong>
              <ul>{q.improved_acceptance_criteria.map((line,i) => <li key={i}>{line}</li>)}</ul></>}
          </section>}
          <p className="meta">{[q.evaluator_provider, q.evaluator_model, q.evaluated_at && date(q.evaluated_at)].filter(Boolean).join(" · ")}</p>
        </details>}
      </>}
    </section>
  );
}

export function ScoreBox({ item }: { item: RecordItem }) {
  const ev = item.evaluation?.content_version === item.version ? item.evaluation : null;
  const score = alignmentOf(item);
  const tone = scoreTone(score);
  return (
    <section className={"score-box " + (score === null ? "neutral" : tone)} aria-labelledby="ca-h">
      <h3 className="ch" id="ca-h">
        Context alignment
      </h3>
      <p className="meta">
        Status · {evaluationState(item)}
        {ev && <> · Content v{ev.content_version}</>}
      </p>
      <div className="score-num">
        <b>{score === null ? "--" : score}</b>
        <span>/ 100</span>
      </div>
      <p className="score-label row">
        <span className={"bar grow " + tone} aria-hidden>
          <i style={{ width: (score ?? 0) + "%" }} />
        </span>
        <span className="meta">{alignmentLabel(item)}</span>
      </p>
      {score !== null && ev?.components && (
        <dl className="dims mt">
          {Object.entries(ev.components).map(([k, n]) => (
            <div key={k}>
              <dt>{label(k)}</dt>
              <dd>
                <span className="bar" aria-hidden>
                  <i style={{ width: (n / (RUBRIC[k] ?? 100)) * 100 + "%" }} />
                </span>
                {n} / {RUBRIC[k] ?? "?"}
              </dd>
            </div>
          ))}
        </dl>
      )}
      <p className="score-sum">
        {score === null
          ? ev?.error ??
            (ev?.alignment_reason ||
              "No evaluation has been recorded for this content version.")
          : ev?.alignment_reason}
      </p>
      {ev?.last_failure && (
        <p className="score-sum" role="status">
          {RECHECK_FAILED} {ev.last_failure}
        </p>
      )}
      {score !== null && item.template && ev && ev.evaluation_version < 2 && (
        <p className="score-sum">
          Scored from the summary fields only, before the whole template was checked.
        </p>
      )}
      {score !== null && ev?.score_caps?.length ? (
        <p className="score-sum">Score limits applied: {ev.score_caps.join("; ")}</p>
      ) : null}
      {(ev?.evaluator_model || ev?.evaluated_at) && (
        <p className="meta mt-sm">
          {[ev?.evaluator_model, ev?.evaluated_at && date(ev.evaluated_at)].filter(Boolean).join(" · ")}
        </p>
      )}
      <p className="score-notice">
        <Info aria-hidden />
        <span>
          The Context Alignment Score is a heuristic review aid, not a calibrated probability of
          correctness. It never approves a requirement. Confirm every requirement against its
          source evidence.
        </span>
      </p>
    </section>
  );
}

const location = (reference: Record<string, unknown>) =>
  Object.entries(reference)
    .filter(([k]) => k !== "offset")
    .map(([k, v]) => k.replaceAll("_", " ") + " " + v)
    .join(" · ");

function Evidence({ item }: { item: RecordItem }) {
  const related = item.evaluation?.retrieved_references ?? [];
  const considered = related.length > 0 && (
    <p className="meta">
      Also retrieved for the evaluator:{" "}
      {related.map((r) => r.filename + " · " + location(r.reference) + " · " + r.segment_id).join("; ")}
    </p>
  );
  if (!item.sources.length)
    return (
      <>
        <p className="meta">No verified quotations.</p>
        {considered}
      </>
    );
  return (
    <div className="ev-list">
      {item.sources.map((s, i) => (
        <figure className="ev" key={i}>
          <blockquote>{s.original_text}</blockquote>
          <figcaption className="meta">
            <FileText aria-hidden className="ic" /> {s.filename} · {location(s.reference)} · {s.segment_id}
          </figcaption>
        </figure>
      ))}
      {considered}
    </div>
  );
}

function HistoryDrawer({ item, onClose }: { item: RecordItem; onClose: () => void }) {
  const [events, setEvents] = useState<EventItem[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<EventItem[]>(
      inProject("/requirements/" + item.requirement_id + "/history", item.project_id),
    )
      .then(setEvents)
      .catch((e) => setError(errorMessage(e)));
  }, [item.requirement_id, item.project_id]);
  return (
    <Drawer
      title="Revision history"
      subtitle={visibleNumber(item) + " · " + item.title}
      onClose={onClose}
    >
      {error && (
        <Note tone="bad" role="alert">
          {error}
        </Note>
      )}
      {!events && !error && <Spinner label="Loading history…" />}
      {events && (
        <ol className="tl">
          {events.map((e) => (
            <li key={e.sequence}>
              <span
                className={
                  "tl-dot " +
                  (e.action === "approved" ? "ok" : e.action === "rejected" ? "bad" : "info")
                }
                aria-hidden
              />
              <div className="row meta">
                <b>v{e.version}</b> · {e.action} · {date(e.at)}
              </div>
              {e.reason && <p className="t2">Reason: {e.reason}</p>}
              {e.content ? (
                <details className="history-entry tl-card mt-sm">
                  <summary>{e.content.title}</summary>
                  <p className="t2">{e.content.description}</p>
                  <Criteria value={e.content} />
                  {e.content.template ? (
                    <div className="tpl">
                      <TemplateSections template={e.content.template} />
                    </div>
                  ) : (
                    <p className="meta">Template sections unrecorded.</p>
                  )}
                </details>
              ) : (
                <p className="meta">Review status changed to {e.action}.</p>
              )}
            </li>
          ))}
        </ol>
      )}
      <p className="meta mt">
        Alignment scores apply only to the content version they were computed for.
      </p>
    </Drawer>
  );
}

function RewriteDrawer({
  item,
  onClose,
  onSaved,
}: {
  item: RecordItem;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [draft, setDraft] = useState<Content>(() => structuredClone(content(item)));
  const [instructions, setInstructions] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  // Every request names the project that owns the requirement.
  const at = (suffix = "") =>
    inProject("/requirements/" + item.requirement_id + suffix, item.project_id);
  const guard = { sequence: item.sequence, version: item.version, expected_status: item.status };
  const invalid =
    !draft.title.trim() ||
    !draft.description.trim() ||
    (draft.template
      ? draft.template.criteria.some((c) => !(c.title + c.given + c.when + c.then).trim()) ||
        draft.template.functional.some((f) => !f.behaviour.trim()) ||
        draft.template.workflow.some((w) => !(w.actor_action + w.system_response).trim())
      : draft.acceptance_criteria.some((c) => !c.description.trim()));
  async function run(kind: string, fn: () => Promise<void>) {
    setBusy(kind);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  }
  const setCriterion = (i: number, patch: Partial<Content["acceptance_criteria"][number]>) =>
    setDraft({
      ...draft,
      acceptance_criteria: draft.acceptance_criteria.map((x, j) => (j === i ? { ...x, ...patch } : x)),
    });
  return (
    <Drawer
      wide
      title="Rewrite requirement"
      subtitle={visibleNumber(item) + " · v" + item.version}
      onClose={onClose}
      footer={
        <>
          <span className="meta grow">
            Saving creates v{item.version + 1}, returns it to pending review and clears its
            alignment score until it is reevaluated.
          </span>
          <button type="button" className="btn" onClick={onClose} disabled={!!busy}>
            Cancel
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={invalid || !!busy}
            onClick={() =>
              void run("save", async () => {
                await api(
                  at("/revision"),
                  json({
                    ...guard,
                    content: {
                      ...draft,
                      clarification_notes: draft.clarification_notes.filter((n) => n.trim()),
                    },
                  }),
                );
                onSaved();
              })
            }
          >
            {busy === "save" && <span className="spin" aria-hidden />}
            Save Revision
          </button>
        </>
      }
    >
      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}
      <div className="rw-grid">
        <div className="rw-orig">
          <span className="rw-label">Original · v{item.version}</span>
          <b>{item.title}</b>
          <p className="t2">{item.description}</p>
          {item.template && storySentence(item.template.story) && (
            <p className="t2">{storySentence(item.template.story)}</p>
          )}
          <Criteria value={item} />
          {item.template && (
            <div className="tpl">
              <TemplateSections template={item.template} />
            </div>
          )}
        </div>
        <fieldset className="rw-new" disabled={!!busy} style={{ border: 0, padding: 0, margin: 0 }}>
          <span className="rw-label proposed">Proposed revision</span>
          <div className="rw-ai">
            <label htmlFor="rw-instr" className="ch">
              AI rewrite instructions
            </label>
            <textarea
              id="rw-instr"
              className="textarea sm"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Describe the revision you want"
              rows={2}
            />
            <div className="row">
              <button
                type="button"
                className="btn sm"
                disabled={!instructions.trim()}
                onClick={() =>
                  void run("propose", async () =>
                    setDraft(
                      await api<Content>(at("/proposal"), json({ ...guard, instructions })),
                    ),
                  )
                }
              >
                {busy === "propose" ? <span className="spin" aria-hidden /> : <Sparkles aria-hidden />}
                Propose rewrite
              </button>
              <span className="meta">The proposal fills the fields below. Nothing is saved until you confirm.</span>
            </div>
          </div>
          <div className="field">
            <label htmlFor="rw-title">Title</label>
            <input
              id="rw-title"
              className="input"
              value={draft.title}
              onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor="rw-desc">Description</label>
            <textarea
              id="rw-desc"
              className="textarea"
              rows={4}
              value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            />
          </div>
          {draft.template ? (
            <>
              <TemplateEditor
                value={draft.template}
                original={item.template}
                onChange={(t) => setDraft({ ...draft, template: t })}
              />
              <p className="meta">
                The acceptance criteria and clarification notes stored with this requirement are
                derived from the template above.
              </p>
              {draft.sections && (
                <SectionsEditor
                  value={draft.sections}
                  onChange={(sections) => setDraft({ ...draft, sections })}
                  criterionRefs={draft.template.criteria.map((c) => c.ref)}
                />
              )}
            </>
          ) : (
            <LegacyFields draft={draft} setDraft={setDraft} setCriterion={setCriterion} />
          )}
          {invalid && (
            <p className="meta err-text">
              Title, description, every behaviour, workflow step and criterion need text.
            </p>
          )}
        </fieldset>
      </div>
    </Drawer>
  );
}

/** The flat editors a legacy requirement without a template still needs. */
function LegacyFields({
  draft,
  setDraft,
  setCriterion,
}: {
  draft: Content;
  setDraft: (c: Content) => void;
  setCriterion: (i: number, patch: Partial<Content["acceptance_criteria"][number]>) => void;
}) {
  return (
    <>
          <div className="field">
            <span className="ch">Acceptance criteria</span>
            <ul className="ac-edit criteria-edit">
              {draft.acceptance_criteria.map((c, i) => (
                <li key={i}>
                  <textarea
                    className="textarea"
                    aria-label={"Criterion " + (i + 1)}
                    value={c.description}
                    onChange={(e) => setCriterion(i, { description: e.target.value })}
                  />
                  <select
                    className="select"
                    aria-label={"Origin " + (i + 1)}
                    value={c.origin}
                    onChange={(e) =>
                      setCriterion(i, { origin: e.target.value as "explicit" | "suggested" })
                    }
                  >
                    <option value="explicit">Explicit</option>
                    <option value="suggested">Suggested</option>
                  </select>
                  <button
                    type="button"
                    className="iconbtn"
                    aria-label={"Remove criterion " + (i + 1)}
                    onClick={() =>
                      setDraft({
                        ...draft,
                        acceptance_criteria: draft.acceptance_criteria.filter((_, j) => i !== j),
                      })
                    }
                  >
                    <X />
                  </button>
                </li>
              ))}
            </ul>
            <button
              type="button"
              className="linkbtn ctx-new"
              onClick={() =>
                setDraft({
                  ...draft,
                  acceptance_criteria: [
                    ...draft.acceptance_criteria,
                    { description: "", origin: "suggested" },
                  ],
                })
              }
            >
              <Plus aria-hidden />
              Add criterion
            </button>
          </div>
          <div className="field">
            <label htmlFor="rw-notes">Clarification notes · one per line</label>
            <textarea
              id="rw-notes"
              className="textarea sm"
              value={draft.clarification_notes.join("\n")}
              onChange={(e) =>
                setDraft({ ...draft, clarification_notes: e.target.value.split("\n") })
              }
            />
          </div>
    </>
  );
}

/** Full requirement detail. Read-only mode hides every state-changing action. */
export function RequirementDetail({
  item,
  catalog,
  readOnly = false,
  onChanged,
  onBack,
}: {
  item: RecordItem;
  catalog: Catalog;
  readOnly?: boolean;
  onChanged?: (deleted?: boolean) => void;
  onBack?: () => void;
}) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [drawer, setDrawer] = useState<"" | "rewrite" | "history" | "delete">("");
  const [upgrading, setUpgrading] = useState(false);
  // Every request names the project that owns the requirement.
  const at = (suffix = "") =>
    inProject("/requirements/" + item.requirement_id + suffix, item.project_id);
  const guard = { sequence: item.sequence, version: item.version, expected_status: item.status };
  const frozen = item.status === "approved";
  async function run(kind: string, fn: () => Promise<void>) {
    setBusy(kind);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  }
  const decide = (status: "approved" | "rejected", reason?: string) =>
    run(status, async () => {
      await api(at("/decision"), json({ ...guard, status, ...(reason ? { reason } : {}) }));
      setRejecting(false);
      onChanged?.();
    });
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  return (
    <article className="panel detail" aria-label={"Requirement " + visibleNumber(item)}>
      <div className="dt-head">
        {onBack && (
          <button type="button" className="linkbtn mobile-back" onClick={onBack}>
            <ArrowLeft aria-hidden className="ic" />
            Back to list
          </button>
        )}
        <div className="row wrap">
          <Status value={item.status} />
          <span className="meta">{visibleNumber(item)}</span>
          <span className="meta">v{item.version}</span>
          {frozen && (
            <span className="chip">
              <LockKeyhole aria-hidden />
              Frozen
            </span>
          )}
          {item.clarification_required && (
            <span className="chip">
              <CircleHelp aria-hidden />
              Needs clarification
            </span>
          )}
        </div>
        <h2 className="dt-title">{item.title}</h2>
        <p className="meta">
          {contextNames(item, catalog).join(" › ")} · {item.session_title || "Untitled analysis"}
          {item.approved_at && <> · Approved {date(item.approved_at)}</>}
        </p>
        <div className="dt-acts">
          {!readOnly && (
            <>
              <button
                type="button"
                className="btn primary"
                disabled={!!busy || frozen}
                onClick={() => void decide("approved")}
              >
                {busy === "approved" ? <span className="spin" aria-hidden /> : <Check aria-hidden />}
                Approve
              </button>
              <button
                type="button"
                className="btn"
                disabled={!!busy || frozen || item.status === "rejected"}
                onClick={() => {
                  setReason("");
                  setError("");
                  setRejecting(true);
                }}
              >
                <X aria-hidden />
                Reject
              </button>
              {!frozen && (
                <>
                  <button
                    type="button"
                    className="btn"
                    disabled={!!busy}
                    onClick={() => setDrawer("rewrite")}
                  >
                    <Pencil aria-hidden />
                    Rewrite
                  </button>
                  {item.template && !item.sections && (
                    <button type="button" className="btn" disabled={!!busy} onClick={() => setUpgrading(true)}>
                      <ListChecks aria-hidden />
                      Upgrade to template 2.0
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn"
                    disabled={!!busy}
                    onClick={() =>
                      void run("reevaluate", async () => {
                        await api(at("/reevaluation"), json(guard));
                        onChanged?.();
                      })
                    }
                  >
                    {busy === "reevaluate" ? (
                      <span className="spin" aria-hidden />
                    ) : (
                      <ScanSearch aria-hidden />
                    )}
                    Reevaluate
                  </button>
                </>
              )}
            </>
          )}
          <button
            type="button"
            className="btn"
            disabled={!!busy}
            onClick={() => setDrawer("history")}
          >
            <History aria-hidden />
            History
          </button>
          {!readOnly && (
            <>
              <span className="grow" />
              <button
                type="button"
                className="iconbtn"
                aria-label={"Delete " + visibleNumber(item)}
                title="Delete requirement"
                disabled={!!busy}
                onClick={() => setDrawer("delete")}
              >
                <Trash2 />
              </button>
            </>
          )}
        </div>
        {error && !rejecting && (
          <div className="mt">
            <Note tone="bad" role="alert">
              {error}
            </Note>
          </div>
        )}
        {item.status === "rejected" && item.rejection_reason && (
          <div className="mt">
            <Note tone="warn">Rejected: {item.rejection_reason}</Note>
          </div>
        )}
      </div>
      <div className="dt-body">
        <div className="dt-main">
          <section className="dsec">
            <h3 className="dsec-h">Description</h3>
            <p className="dt-desc">{item.description}</p>
          </section>
          {item.template ? (
            <>
              <Standard
                item={item}
                template={item.template}
                onHistory={() => setDrawer("history")}
              />
              {item.sections ? (
                <SectionsView sections={item.sections} />
              ) : (
                <p className="meta">
                  Sections 6 to 12 of the standard template (rules, exception scenarios, NFRs, data and
                  permissions, risks, QA notes, sign-off record) exist only on a requirement upgraded to
                  template 2.0. This one is version 1.0 and is unchanged.
                </p>
              )}
              <section className="dsec">
                <h3 className="dsec-h">Authoring and quality checklist</h3>
                <AuthoringChecklist path={at("/checklist")} key={item.version} />
              </section>
            </>
          ) : (
            <>
              <section className="dsec">
                <h3 className="dsec-h">Acceptance criteria</h3>
                <Criteria value={item} />
              </section>
              {item.clarification_notes.length > 0 && (
                <section className="dsec flag-sec q">
                  <h3 className="dsec-h">
                    <CircleHelp aria-hidden />
                    Clarification notes
                  </h3>
                  <ul>
                    {item.clarification_notes.map((n, i) => (
                      <li key={i}>{n}</li>
                    ))}
                  </ul>
                </section>
              )}
              <section className="dsec">
                <h3 className="dsec-h">
                  <Quote aria-hidden />
                  Source evidence
                </h3>
                <Evidence item={item} />
              </section>
              <section className="dsec">
                <p className="meta">
                  The standardized template sections are unrecorded for this requirement.
                  {item.status === "approved" &&
                    " Its original approved content is preserved exactly as it was written."}
                </p>
              </section>
            </>
          )}
        </div>
        <aside className="dt-side">
          <QualityBox item={item} />
        </aside>
      </div>
      {upgrading && (
        <Confirm
          title="Upgrade to template 2.0"
          confirm="Upgrade"
          busy={busy === "upgrade"}
          onClose={() => setUpgrading(false)}
          onConfirm={() =>
            void run("upgrade", async () => {
              await api(at("/upgrade"), json(guard));
              setUpgrading(false);
              onChanged?.();
            })
          }
        >
          This adds the sections 6 to 12 of the standard template, all blank, as v{item.version + 1}. The
          existing content is carried over unchanged, nothing is filled in for you, and the requirement
          returns to pending review with its alignment score cleared until it is reevaluated.
        </Confirm>
      )}
      {drawer === "rewrite" && (
        <RewriteDrawer
          item={item}
          onClose={() => setDrawer("")}
          onSaved={() => {
            setDrawer("");
            onChanged?.();
          }}
        />
      )}
      {drawer === "history" && <HistoryDrawer item={item} onClose={() => setDrawer("")} />}
      {rejecting && (
        <Confirm
          title="Reject requirement?"
          confirm="Reject requirement"
          danger
          busy={busy === "rejected"}
          disabled={!reason.trim()}
          onClose={() => setRejecting(false)}
          onConfirm={() => void decide("rejected", reason.trim())}
        >
          <div className="stack-v gap-sm">
            <p>
              {visibleNumber(item)} · {item.title} moves to Rejected Requirements. Say why it is being
              rejected.
            </p>
            <div className="field">
              <label htmlFor="reject-reason">Reason for rejection</label>
              <textarea
                id="reject-reason"
                className="textarea"
                rows={4}
                maxLength={4000}
                autoFocus
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            </div>
            {error && (
              <Note tone="bad" role="alert">
                {error}
              </Note>
            )}
          </div>
        </Confirm>
      )}
      {drawer === "delete" && (
        <Confirm
          title="Delete requirement?"
          confirm="Delete permanently"
          danger
          busy={busy === "delete"}
          onClose={() => setDrawer("")}
          onConfirm={() =>
            void run("delete", async () => {
              await api(at(), { method: "DELETE" });
              setDrawer("");
              onChanged?.(true);
            })
          }
        >
          {visibleNumber(item)} · {item.title} and its revision history will be permanently
          deleted. This cannot be undone.
        </Confirm>
      )}
    </article>
  );
}

function Summary({ session, rows }: { session: Session; rows: RecordItem[] }) {
  const u = session.usage;
  const stats: [string, number][] = [
    ["Total", rows.length],
    ["Pending", rows.filter((r) => r.status === "pending").length],
    ["Approved", rows.filter((r) => r.status === "approved").length],
    ["Rejected", rows.filter((r) => r.status === "rejected").length],
    ["Evaluated", rows.filter((r) => alignmentOf(r) !== null).length],
  ];
  const scores = rows.flatMap((r) => {
    const s = currentQuality(r)?.quality_score;
    return typeof s === "number" ? [s] : [];
  });
  const overall = scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : null;
  const band = overall === null ? "" : overall >= 90 ? "Excellent" : overall >= 75 ? "Good" : overall >= 60 ? "Average" : overall >= 40 ? "Poor" : "Very Poor";
  const tone = overall === null ? "" : overall >= 75 ? "c-ok" : overall >= 60 ? "c-warn" : "c-bad";
  return (
    <section className="panel summ" aria-label="Analysis summary">
      <div className="summ-main">
        <h2 className="ch">{session.session_title || "Untitled analysis"}</h2>
        <p className="t2 mt-sm">{session.summary || session.error || session.stage}</p>
      </div>
      <dl className="summ-stats">
        <div
          title={
            overall === null
              ? "No requirement has a current quality score yet."
              : "Average of the current quality scores of " + scores.length + " of " + rows.length + " requirements."
          }
        >
          <dt>Overall quality</dt>
          <dd className={tone}>
            {overall ?? "—"}
            {overall !== null && <span className="summ-of"> / 100</span>}
          </dd>
          <dd className="summ-band">{overall === null ? "Not scored" : band + " · " + scores.length + "/" + rows.length + " scored"}</dd>
        </div>
        {stats.map(([k, n]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{n}</dd>
          </div>
        ))}
      </dl>
      <dl className="summ-meta">
        <div>
          <dt>Sources</dt>
          <dd>{session.sources?.map((s) => s.filename).join(", ") || session.source_count}</dd>
        </div>
        {u && (
          <>
            <div>
              <dt>Model</dt>
              <dd>
                {u.provider ?? "provider"} · {u.model ?? "model"}
              </dd>
            </div>
            <div>
              <dt>Tokens</dt>
              <dd>
                {u.tokens_available
                  ? `${number(u.input_tokens)} in · ${number(u.output_tokens)} out · ${number(u.total_tokens)} total tokens`
                  : "Token usage unavailable"}
              </dd>
            </div>
            <div>
              <dt>Requests</dt>
              <dd>
                {u.requests} {u.requests === 1 ? "request" : "requests"}
                {u.retries ? " · " + u.retries + " retries" : ""}
              </dd>
            </div>
            <div>
              <dt>Cost and context</dt>
              <dd>{costAndContext(u)}</dd>
            </div>
            <div>
              <dt>Time</dt>
              <dd>
                {(u.analysis_seconds ?? u.inference_seconds).toFixed(1)}s processing ·{" "}
                {u.inference_seconds.toFixed(1)}s inference
              </dd>
            </div>
          </>
        )}
      </dl>
    </section>
  );
}

const inputLabels: Record<string, string> = {
  text: "Text",
  voice: "Voice recording",
  audio: "Audio",
  word: "Word document",
  excel: "Excel spreadsheet",
  video: "Video",
};

/** Everything the model was given for an analysis: each source, its type and its extracted text. */
/** Rebuild a source's text from its stored pieces; a non-zero offset continues the same line. */
const inputText = (segments: SourceInput["segments"]) =>
  segments.map((g, i) => (i && !g.reference.offset ? "\n" : "") + g.text).join("");

function HumanInput({ session, project }: { session: Session; project: string }) {
  const [open, setOpen] = useState(false);
  const [inputs, setInputs] = useState<SourceInput[] | null>(null);
  const [error, setError] = useState("");
  const id = session.session_id;
  useEffect(() => {
    setInputs(null);
    setError("");
  }, [id]);
  useEffect(() => {
    if (!open || inputs) return;
    let live = true;
    api<SourceInput[]>(inProject("/analyses/" + id + "/inputs", project))
      .then((rows) => live && setInputs(rows))
      .catch((e) => live && setError(errorMessage(e)));
    return () => {
      live = false;
    };
  }, [open, inputs, id, project]);
  const count = session.source_count;
  return (
    <details className="panel mb input-panel" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        Your input · {count} {count === 1 ? "source" : "sources"}
      </summary>
      <div className="input-body">
        {error && (
          <Note tone="bad" role="alert">
            {error}
          </Note>
        )}
        {open && !inputs && !error && <Spinner label="Loading input…" />}
        {inputs?.map((s) => (
          <section className="input-src" key={s.source_id}>
            <div className="row wrap">
              <b>{s.filename}</b>
              <span className="chip">{inputLabels[s.source_type] ?? s.source_type}</span>
            </div>
            {s.source_type !== "text" && (
              <span className="meta">
                {["voice", "audio", "video"].includes(s.source_type)
                  ? "Transcript of what was said"
                  : "Text read from your file"}
              </span>
            )}
            {s.segments.length ? (
              <blockquote className="input-text">{inputText(s.segments)}</blockquote>
            ) : (
              <p className="meta">No text is stored for this source.</p>
            )}
          </section>
        ))}
      </div>
    </details>
  );
}

const qualityRanges = [
  { min: 90, max: 100, label: "Excellent" },
  { min: 75, max: 89, label: "Good" },
  { min: 60, max: 74, label: "Average" },
  { min: 40, max: 59, label: "Poor" },
  { min: 1, max: 39, label: "Very Poor" },
];

function Filters({
  q,
  setQ,
  status,
  setStatus,
  alignment,
  setAlignment,
  order,
  setOrder,
  approved,
}: {
  q: string;
  setQ: (v: string) => void;
  status: string;
  setStatus: (v: string) => void;
  alignment: string;
  setAlignment: (v: string) => void;
  order: string;
  setOrder: (v: string) => void;
  approved: boolean;
}) {
  return (
    <div className="filters mb">
      <label className="search">
        <Search aria-hidden className="ic" />
        <input
          aria-label="Search requirements"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search ID, title or description"
        />
      </label>
      {!approved && (
        <select
          className="select"
          aria-label="Status filter"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">All statuses</option>
          {["pending", "approved", "rejected"].map((c) => (
            <option key={c} value={c}>
              {c[0].toUpperCase() + c.slice(1)}
            </option>
          ))}
        </select>
      )}
      <select
        className="select"
        aria-label="Quality score range"
        value={alignment}
        onChange={(e) => setAlignment(e.target.value)}
      >
        <option value="">All score ranges</option>
        {qualityRanges.map(({ min, max, label }) => (
          <option key={label} value={label}>{min}–{max} · {label}</option>
        ))}
        <option>{notEvaluated}</option>
      </select>
      <select
        className="select"
        aria-label="Sort requirements"
        value={order}
        onChange={(e) => setOrder(e.target.value)}
      >
        <option value="updated">Recently updated</option>
        <option value="lowest">Lowest quality first</option>
        <option value="highest">Highest quality first</option>
        <option value="id">Requirement ID</option>
      </select>
    </div>
  );
}

export function Review({
  approved,
  rejected = false,
  sid,
  setSid,
  context,
  onContext,
}: {
  approved: boolean;
  /** List the project's rejected requirements instead of reviewing an analysis. */
  rejected?: boolean;
  sid: string;
  setSid: (v: string) => void;
  context: Context;
  onContext: (c: Context) => void;
}) {
  const { catalog } = useCatalog();
  const archive = approved || rejected;
  const scope = new URLSearchParams(Object.entries(context).filter(([, v]) => v)).toString();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [rows, setRows] = useState<RecordItem[]>([]);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState(false);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [alignment, setAlignment] = useState("");
  const [order, setOrder] = useState("updated");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [tick, setTick] = useState(0);
  const [removing, setRemoving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const refresh = () => setTick((t) => t + 1);

  const project = context.project_id;
  useEffect(() => {
    let live = true;
    async function load() {
      if (!project) {
        setRows([]);
        setSessions([]);
        setSession(null);
        setBusy(false);
        return;
      }
      setBusy(true);
      setError("");
      try {
        if (archive) {
          const filter = approved ? "approved=true&" : "status=rejected&";
          const all = await api<RecordItem[]>("/requirements?" + filter + scope);
          if (live) setRows(all);
          return;
        }
        const all = await api<Session[]>("/analyses?" + scope);
        if (!live) return;
        setSessions(all);
        if (!all.length) {
          setSession(null);
          setRows([]);
          if (sid) setSid("");
          return;
        }
        // Requirements are reviewed one analysis at a time: none are loaded until one is chosen.
        if (!sid) {
          setSession(null);
          setRows([]);
          return;
        }
        const [s, r] = await Promise.all([
          api<Session>(inProject("/analyses/" + sid, project)),
          api<RecordItem[]>(
            inProject("/requirements?session_id=" + encodeURIComponent(sid), project),
          ),
        ]);
        if (live) {
          setSession(s);
          setRows(r);
        }
      } catch (e) {
        if (live) {
          setRows([]);
          setSession(null);
          setError(errorMessage(e));
        }
      } finally {
        if (live) setBusy(false);
      }
    }
    void load();
    return () => {
      live = false;
    };
  }, [approved, archive, sid, setSid, tick, scope, project]);

  // Unevaluated records sort as -1 so the lowest-first order surfaces them for manual review.
  const rank = (r: RecordItem) => currentQuality(r)?.quality_score ?? -1;
  const filtered = rows
    .filter(
      (r) =>
        (!status || r.status === status) &&
        (!alignment ||
          (alignment === notEvaluated
            ? rank(r) === -1
            : qualityRanges.some(({min, max, label}) => label === alignment && rank(r) >= min && rank(r) <= max))) &&
        [r.title, r.description, visibleNumber(r), r.session_title || ""]
          .join(" ")
          .toLowerCase()
          .includes(q.toLowerCase()),
    )
    .sort((a, b) =>
      order === "lowest"
        ? rank(a) - rank(b)
        : order === "highest"
          ? rank(b) - rank(a)
          : order === "id"
            ? visibleNumber(a).localeCompare(visibleNumber(b), undefined, { numeric: true })
            : 0,
    );
  const current = archive
    ? rows.find((r) => r.requirement_id === selected)
    : (filtered.find((r) => r.requirement_id === selected) ?? filtered[0]);
  const filtering = !!(q || status || alignment);
  const running = !!session && ["queued", "processing", "failing"].includes(session.status);

  const choosing = !archive && !sid && sessions.length > 0;
  const empty = (
    <section className="panel">
      <Empty
        icon={ClipboardCheck}
        title={
          choosing
            ? "Select an analysis session"
            : filtering
              ? "No matching requirements"
              : approved
                ? "No approved requirements yet"
                : rejected
                  ? "No rejected requirements"
                  : "No requirements to review"
        }
      >
        {choosing
          ? "Choose an analysis session above to review its requirements."
          : filtering
            ? "Adjust the search or filters."
            : approved
              ? "Approve a requirement in Review to see it here."
              : rejected
                ? "Requirements you reject in Review are kept here."
                : "Generate an analysis or select a completed session."}
      </Empty>
    </section>
  );

  return (
    <>
      <PageHeader
        title={approved ? "Approved Requirements" : rejected ? "Rejected Requirements" : "Review Requirements"}
        description={
          approved
            ? "Frozen requirements with their evidence, evaluation and revision history."
            : rejected
              ? "Requirements that were rejected in review. Open one to approve it after all, or delete it."
              : "Check each requirement against its source evidence, then approve, reject or revise it."
        }
        actions={
          <button type="button" className="btn" aria-label="Refresh requirements" onClick={refresh}>
            <RefreshCw aria-hidden />
            Refresh
          </button>
        }
      />
      <section className="panel ctx mb">
        <ContextPicker
          requireProject
          value={context}
          onChange={(v) => {
            onContext(v);
            setSid("");
            setSelected("");
          }}
        />
        {!archive && sessions.length > 0 && (
          <div className="row mt" style={{ alignItems: "flex-end" }}>
            <div className="field grow">
              <label htmlFor="analysis-picker">Analysis session</label>
              <select
                id="analysis-picker"
                className="select"
                value={sid}
                onChange={(e) => {
                  setSid(e.target.value);
                  setSelected("");
                }}
              >
                <option value="">Select an analysis</option>
                {sessions.map((s) => (
                  <option key={s.session_id} value={s.session_id}>
                    {s.session_title || "Untitled analysis"} · {s.source_count}{" "}
                    {s.source_count === 1 ? "source" : "sources"} ·{" "}
                    {s.status[0].toUpperCase() + s.status.slice(1)} · {shortDate(s.created_at)}
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              className="btn"
              aria-label="Delete analysis session"
              disabled={busy || !session || running}
              onClick={() => setRemoving(true)}
            >
              <Trash2 aria-hidden />
              Delete analysis
            </button>
          </div>
        )}
      </section>
      {!archive && session && !busy && <Summary session={session} rows={rows} />}
      {!archive && session && !busy && <HumanInput session={session} project={project} />}
      {session?.evaluation_error && !busy && (
        <div className="mb">
          <Note tone="warn">{session.evaluation_error}</Note>
        </div>
      )}
      {!project && (
        <section className="panel">
          <Empty icon={ClipboardCheck} title="Select a project">
            {archive
              ? (approved ? "Approved" : "Rejected") +
                " requirements are shown one project at a time. Choose a project above."
              : "Requirements are reviewed one project at a time. Choose a project above."}
          </Empty>
        </section>
      )}
      <div hidden={!project}>
      <Filters
        {...{ q, setQ, status, setStatus, alignment, setAlignment, order, setOrder }}
        approved={archive}
      />
      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}
      {busy ? (
        <Spinner label="Loading requirements…" />
      ) : archive ? (
        filtered.length ? (
          <section className="panel">
            <div className="tbl-wrap">
              <table className="tbl">
                <caption className="sr-only">{approved ? "Approved" : "Rejected"} requirements</caption>
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>Title</th>
                    <th>Project</th>
                    <th>Feature</th>
                    <th>Release</th>
                    <th>Requirement quality</th>
                    <th>{approved ? "Approved" : "Rejected"}</th>
                    {!approved && <th>Reason</th>}
                    <th>State</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((r) => {
                    const [p, f, rel] = contextNames(r, catalog);
                    const quality = currentQuality(r);
                    return (
                      <tr
                        key={r.requirement_id}
                        className="clickable"
                        onClick={() => setSelected(r.requirement_id)}
                      >
                        <td className="meta">{visibleNumber(r)}<div>{r.session_title || "Untitled analysis"}</div></td>
                        <td>
                          <button
                            type="button"
                            className="rowlink"
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelected(r.requirement_id);
                            }}
                          >
                            {r.title}
                          </button>
                        </td>
                        <td>{p}</td>
                        <td>{f}</td>
                        <td>{rel}</td>
                        <td>
                          {quality ? `${quality.quality_score} / 100 · ${quality.classification}` : notEvaluated}
                        </td>
                        <td className="nowrap">
                          {approved
                            ? r.approved_at
                              ? shortDate(r.approved_at)
                              : "—"
                            : r.updated_at
                              ? shortDate(r.updated_at)
                              : "—"}
                        </td>
                        {!approved && <td className="t2">{r.rejection_reason || "—"}</td>}
                        <td>
                          {approved ? (
                            <span className="chip">
                              <LockKeyhole aria-hidden />
                              Frozen
                            </span>
                          ) : (
                            <Status value={r.status} />
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        ) : (
          empty
        )
      ) : current ? (
        <div className={"split " + (detail ? "mv-detail" : "mv-list")}>
          <section className="panel list-pane" aria-label="Requirements">
            <div className="lp-h meta">
              {filtered.length} of {rows.length} requirement{rows.length === 1 ? "" : "s"}
            </div>
            <ul className="rq-list">
              {filtered.map((r) => (
                <li key={r.requirement_id}>
                  <button
                    type="button"
                    className={"rq" + (current.requirement_id === r.requirement_id ? " on" : "")}
                    aria-current={current.requirement_id === r.requirement_id}
                    onClick={() => {
                      setSelected(r.requirement_id);
                      setDetail(true);
                    }}
                  >
                    <span className="row meta">
                      <span>
                        {visibleNumber(r)} · v{r.version}
                      </span>
                      <span className="score-pill" title="Requirement quality">{currentQuality(r)?.quality_score ?? "—"}</span>
                    </span>
                    <span className="rq-t">{r.title}</span>
                    <span className="row meta">
                      <Status value={r.status} />
                      {r.clarification_required && (
                        <span>
                          <CircleHelp aria-label="Needs clarification" className="ic" />
                        </span>
                      )}
                    </span>
                    {!sid && <span className="meta">{r.session_title || "Untitled analysis"}</span>}
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <div className="detail">
            <RequirementDetail
              key={current.requirement_id + "-" + current.version + "-" + current.status}
              item={current}
              catalog={catalog}
              onBack={() => setDetail(false)}
              onChanged={(deleted) => {
                if (deleted) {
                  setSelected("");
                  setDetail(false);
                }
                refresh();
              }}
            />
          </div>
        </div>
      ) : (
        empty
      )}
      </div>
      {archive && current && (
        <Drawer
          wide
          title={visibleNumber(current) + " · " + current.title}
          subtitle={approved ? "Approved and frozen. Read-only." : "Rejected. Reopen it by approving, or delete it."}
          onClose={() => setSelected("")}
        >
          {approved ? (
            <RequirementDetail item={current} catalog={catalog} readOnly />
          ) : (
            <RequirementDetail
              key={current.requirement_id + "-" + current.version + "-" + current.status}
              item={current}
              catalog={catalog}
              onChanged={() => {
                setSelected("");
                refresh();
              }}
            />
          )}
        </Drawer>
      )}
      {removing && session && (
        <Confirm
          title="Delete analysis?"
          confirm="Delete permanently"
          danger
          busy={deleting}
          onClose={() => setRemoving(false)}
          onConfirm={async () => {
            setDeleting(true);
            setError("");
            try {
              await api(inProject("/analyses/" + session.session_id, project), {
                method: "DELETE",
              });
              setRemoving(false);
              setSid("");
              setSelected("");
              setSession(null);
              refresh();
            } catch (e) {
              setError(errorMessage(e));
              setRemoving(false);
            } finally {
              setDeleting(false);
            }
          }}
        >
          {session.session_title || "Untitled analysis"} and all {rows.length} of its requirements,
          including approved ones, will be permanently deleted. This cannot be undone.
        </Confirm>
      )}
    </>
  );
}
