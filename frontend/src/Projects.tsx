import { useEffect, useMemo, useState } from "react";
import {
  ClipboardList,
  Folder,
  FolderPlus,
  History as HistoryIcon,
  Pencil,
  Plus,
  Search,
  Trash2,
  WandSparkles,
} from "lucide-react";
import {
  alignmentOf,
  api,
  errorMessage,
  json,
  shortDate,
  type AccessSummary,
  type CatalogEntry,
  type RecordItem,
  visibleNumber,
  type Session,
} from "./api";
import { anyHome, canAnything, type Can, type ProjectHomes } from "./access/model";
import { AlignmentBar, Drawer, Empty, Note, PageHeader, Panel, Status, useToast } from "./ui";

export type Context = { project_id: string; feature_id: string; release_id: string };
export const emptyContext: Context = { project_id: "", feature_id: "", release_id: "" };
type Kind = "projects" | "features" | "releases";
export type Catalog = Record<Kind, CatalogEntry[]>;
const kinds: Kind[] = ["projects", "features", "releases"];
const keys = { projects: "project_id", features: "feature_id", releases: "release_id" } as const;
const labels = { projects: "Project", features: "Feature", releases: "Release" };
/** What the server asks for before it creates one: a feature or release is saved as an update of its project. */
export const creating: Record<Kind, string> = {
  projects: "projects.create",
  features: "projects.update",
  releases: "projects.update",
};
/** What the server asks for before it edits (PUT) or deletes (DELETE) a project, feature or release. */
export const editPermission = "projects.update";
export const deletePermission = "projects.delete";
const empty: Catalog = { projects: [], features: [], releases: [] };

/** A figure the server withheld (no permission to read it) is shown as a dash, never as zero. */
export const figure = (n?: number) => (n === undefined ? "–" : n);

export function useAccess() {
  const [access, setAccess] = useState<AccessSummary | null>(null);
  useEffect(() => {
    let live = true;
    api<AccessSummary>("/access/me")
      .then((row) => live && setAccess(row))
      .catch(() => live && setAccess(null));
    return () => {
      live = false;
    };
  }, []);
  return access;
}

export function useCatalog() {
  const [catalog, setCatalog] = useState<Catalog>(empty);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const refresh = () => setTick((n) => n + 1);
    window.addEventListener("catalog-changed", refresh);
    return () => window.removeEventListener("catalog-changed", refresh);
  }, []);
  useEffect(() => {
    let live = true;
    Promise.all(kinds.map((k) => api<CatalogEntry[]>("/catalog/" + k)))
      .then((rows) => {
        if (live) {
          setCatalog({ projects: rows[0], features: rows[1], releases: rows[2] });
          setError("");
        }
      })
      .catch((e) => {
        if (live) {
          // A refused or failed request is an error, not an empty workspace.
          setCatalog(empty);
          setError(errorMessage(e));
        }
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [tick]);
  return { catalog, error, loading, reload: () => setTick((n) => n + 1) };
}

export const announceCatalog = () => window.dispatchEvent(new Event("catalog-changed"));

export function contextNames(value: Partial<Context>, catalog: Catalog) {
  return kinds.map(
    (k) =>
      catalog[k].find((r) => r[keys[k]] === value[keys[k]])?.name ||
      "Unmapped " + labels[k].toLowerCase(),
  );
}

export function ContextName({ value, catalog }: { value: Partial<Context>; catalog: Catalog }) {
  return <p className="meta">{contextNames(value, catalog).join(" › ")}</p>;
}

type Editing = {
  kind: Kind;
  id?: string;
  name: string;
  description: string;
  project_id?: string;
  /** A new project only: the portfolio it is created in. Empty means unassigned. */
  portfolio_id?: string;
  /** Open straight on the delete confirmation instead of the edit form. */
  deleting?: boolean;
};

/** Create or edit project, feature or release metadata, or delete it, through the catalog API. */
function Editor({
  editing,
  projectName,
  homes,
  canDelete,
  onClose,
  onSaved,
  onDeleted,
}: {
  editing: Editing;
  /** The project that owns the record. Deleting any record requires typing this name. */
  projectName: string;
  /** Where a new project may be created. Only the New project form reads it. */
  homes: ProjectHomes;
  /** Deleting is offered inside the edit form only to someone who may do it. */
  canDelete: boolean;
  onClose: () => void;
  onSaved: (row: CatalogEntry) => void;
  onDeleted: () => void;
}) {
  // A new project is placed in a portfolio when the person may create into one. Someone who may
  // create only inside a portfolio must choose; someone who may also create unassigned starts there.
  const placing = editing.kind === "projects" && !editing.id && homes.portfolios.length > 0;
  const mustChoose = placing && !homes.unassigned;
  const [draft, setDraft] = useState<Editing>({
    ...editing,
    portfolio_id: mustChoose && homes.portfolios.length === 1 ? homes.portfolios[0].portfolio_id : "",
  });
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState("");
  const label = labels[draft.kind].toLowerCase();
  const [confirming, setConfirming] = useState(!!editing.deleting);
  const [typedName, setTypedName] = useState("");
  if (confirming) {
    // The server checks the name again; this only keeps the button off until it matches.
    const matches = projectName !== "" && typedName === projectName;
    const remove = async () => {
      if (!matches || saving) return;
      setSaving(true);
      setProblem("");
      try {
        await api(
          "/catalog/" + editing.kind + "/" + editing.id,
          json({ project_name: typedName }, "DELETE"),
        );
        announceCatalog();
        onDeleted();
      } catch (e) {
        setProblem(errorMessage(e));
      } finally {
        setSaving(false);
      }
    };
    return (
      <Drawer
        title={"Delete " + label + "?"}
        onClose={() => {
          if (!saving) onClose();
        }}
        footer={
          <>
            <button className="btn" disabled={saving} onClick={onClose}>
              Cancel
            </button>
            <button className="btn danger" disabled={saving || !matches} onClick={() => void remove()}>
              {saving ? "Deleting…" : "Delete permanently"}
            </button>
          </>
        }
      >
        <div className="stack-v">
          <p>
            This permanently deletes the {label} <strong>{editing.name}</strong> and every analysis,
            requirement, source and revision history created under it.
            {editing.kind === "projects"
              ? " All features and releases in this project are deleted too."
              : " The project and its " +
                (editing.kind === "features" ? "releases" : "features") +
                " are kept."}{" "}
            This cannot be undone.
          </p>
          <div className="field">
            <label htmlFor="delete-confirm">
              Type the project name <strong>{projectName}</strong> to confirm
            </label>
            <input
              id="delete-confirm"
              className="input"
              autoFocus
              autoComplete="off"
              value={typedName}
              disabled={saving}
              onChange={(e) => setTypedName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void remove();
              }}
            />
            <span className="hint">The name must match exactly, including capitals and spaces.</span>
          </div>
          {problem && (
            <Note tone="bad" role="alert">
              {problem}
            </Note>
          )}
        </div>
      </Drawer>
    );
  }
  async function save() {
    setSaving(true);
    setProblem("");
    try {
      const body = { name: draft.name.trim(), description: draft.description };
      const row = await api<CatalogEntry>(
        "/catalog/" + draft.kind + (draft.id ? "/" + draft.id : ""),
        json(
          draft.id
            ? body
            : {
                ...body,
                project_id: draft.project_id || null,
                // The portfolio is named only when one was chosen: unassigned is sent as it always was.
                ...(placing && draft.portfolio_id ? { portfolio_id: draft.portfolio_id } : {}),
              },
          draft.id ? "PUT" : "POST",
        ),
      );
      announceCatalog();
      onSaved(row);
    } catch (e) {
      setProblem(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }
  return (
    <Drawer
      title={(draft.id ? "Edit " : "New ") + label}
      subtitle={draft.kind === "projects" ? "Names must be unique." : "Names must be unique within the project."}
      onClose={onClose}
      footer={
        <>
          {editing.id && canDelete && <button className="btn danger" disabled={saving} onClick={() => {
            setProblem(""); setConfirming(true);
          }}>Delete {label}</button>}
          <button className="btn" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button
            className="btn primary"
            form="catalog-editor"
            type="submit"
            disabled={saving || !draft.name.trim() || (mustChoose && !draft.portfolio_id)}
          >
            {saving && <span className="spin" aria-hidden />}
            Save
          </button>
        </>
      }
    >
      <form
        id="catalog-editor"
        className="stack-v"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        {problem && (
          <Note tone="bad" role="alert">
            {problem}
          </Note>
        )}
        <div className="field">
          <label htmlFor="cat-name">Name</label>
          <input
            id="cat-name"
            className="input"
            required
            maxLength={240}
            value={draft.name}
            autoFocus
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
        </div>
        <div className="field">
          <label htmlFor="cat-desc">Description</label>
          <textarea
            id="cat-desc"
            className="textarea sm"
            maxLength={4000}
            value={draft.description}
            onChange={(e) => setDraft({ ...draft, description: e.target.value })}
          />
          <span className="hint">Optional · up to 4,000 characters</span>
        </div>
        {placing && (
          <div className="field">
            <label htmlFor="cat-portfolio">Portfolio</label>
            <select
              id="cat-portfolio"
              className="select"
              required={mustChoose}
              value={draft.portfolio_id ?? ""}
              onChange={(e) => setDraft({ ...draft, portfolio_id: e.target.value })}
            >
              <option value="" disabled={mustChoose}>
                {mustChoose ? "Select a portfolio" : "No portfolio (unassigned)"}
              </option>
              {homes.portfolios.map((p) => (
                <option key={p.portfolio_id} value={p.portfolio_id}>
                  {p.name}
                </option>
              ))}
            </select>
            <span className="hint">
              {mustChoose
                ? "Required · you can create projects only inside a portfolio."
                : "Optional · the project stays unassigned if you leave this empty."}
            </span>
          </div>
        )}
      </form>
    </Drawer>
  );
}

export function ContextPicker({
  value,
  onChange,
  manage = false,
  create = false,
  disabled = false,
  requireProject = false,
  can = canAnything,
  homes = anyHome,
}: {
  value: Context;
  onChange: (v: Context) => void;
  manage?: boolean;
  create?: boolean;
  disabled?: boolean;
  /** Project-specific views: there is no "All projects" choice. */
  requireProject?: boolean;
  /** The "New …" and "Edit …" actions are offered only for what the person may do. */
  can?: Can;
  /** Where a new project may be created: the portfolios offered by the New project form. */
  homes?: ProjectHomes;
}) {
  const { catalog, error } = useCatalog();
  const [editing, setEditing] = useState<Editing | null>(null);
  const complete = Object.values(value).every(Boolean);
  const mayEdit = can(editPermission);
  return (
    <>
      <fieldset className="ctx-grid" disabled={disabled} style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="sr-only">Generation context</legend>
        {kinds.map((kind) => {
          const key = keys[kind];
          const rows = catalog[kind].filter((r) => kind === "projects" || r.project_id === value.project_id);
          const selected = rows.find((r) => r[key] === value[key]);
          const locked = kind !== "projects" && !value.project_id;
          return (
            <div className="field" key={kind}>
              <label htmlFor={"ctx-" + kind}>{labels[kind]}</label>
              <select
                id={"ctx-" + kind}
                className="select"
                aria-label={"Select " + labels[kind]}
                value={value[key]}
                disabled={locked}
                onChange={(e) =>
                  onChange(
                    kind === "projects"
                      ? { ...emptyContext, project_id: e.target.value }
                      : { ...value, [key]: e.target.value },
                  )
                }
              >
                <option value="">
                  {manage || create || (requireProject && kind === "projects") ? "Select a " : "All "}
                  {labels[kind].toLowerCase()}
                  {manage || create || (requireProject && kind === "projects") ? "" : "s"}
                </option>
                {rows.map((r) => (
                  <option key={r[key]} value={r[key]}>
                    {r.name}
                  </option>
                ))}
              </select>
              {(manage || create) && (can(creating[kind]) || (manage && selected && mayEdit)) && (
                <div className="row gap-sm">
                  {can(creating[kind]) && (
                    <button
                      type="button"
                      className="linkbtn ctx-new"
                      disabled={locked}
                      onClick={() =>
                        setEditing({ kind, name: "", description: "", project_id: value.project_id })
                      }
                    >
                      <Plus aria-hidden />
                      New {labels[kind].toLowerCase()}
                    </button>
                  )}
                  {manage && selected && mayEdit && (
                    <button
                      type="button"
                      className="linkbtn ctx-new"
                      onClick={() =>
                        setEditing({
                          kind,
                          id: selected[key],
                          name: selected.name,
                          description: selected.description,
                        })
                      }
                    >
                      <Pencil aria-hidden />
                      Edit {labels[kind].toLowerCase()}
                    </button>
                  )}
                </div>
              )}
            </div>
          );
        })}
        {(manage || create) && (
          <span className={"ctx-state st " + (complete ? "ok" : "warn")}>
            {complete
              ? "Context complete"
              : !value.project_id
                ? "Select a project"
                : "Select a feature and release"}
          </span>
        )}
      </fieldset>
      {error && (
        <div className="mt-sm">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}
      {editing && (
        <Editor
          editing={editing}
          projectName={catalog.projects.find((p) => p.project_id === value.project_id)?.name ?? ""}
          homes={homes}
          canDelete={can(deletePermission)}
          onClose={() => setEditing(null)}
          onDeleted={() => {
            onChange(editing.kind === "projects" ? emptyContext : { ...value, [keys[editing.kind]]: "" });
            setEditing(null);
          }}
          onSaved={(row) => {
            if (!editing.id)
              onChange(
                editing.kind === "projects"
                  ? { ...emptyContext, project_id: row.project_id }
                  : { ...value, [keys[editing.kind]]: row[keys[editing.kind]] as string },
              );
            setEditing(null);
          }}
        />
      )}
    </>
  );
}

const tabs = [
  { id: "overview", label: "Overview" },
  { id: "features", label: "Features" },
  { id: "releases", label: "Releases" },
  { id: "requirements", label: "Requirements" },
  { id: "history", label: "Analysis History" },
  { id: "documents", label: "Documents", soon: true },
  { id: "briefs", label: "Project Briefs", soon: true },
  { id: "architecture", label: "Architecture", soon: true },
  { id: "plans", label: "Release Plans", soon: true },
];

function Counts({ counts }: { counts?: Record<string, number> }) {
  return (
    <div className="pc-stats">
      <span>
        <b>{figure(counts?.total)}</b> requirements
      </span>
      <span>
        <b className="c-ok">{figure(counts?.approved)}</b> approved
      </span>
      <span>
        <b className="c-warn">{figure(counts?.pending)}</b> pending
      </span>
      <span>
        <b>{figure(counts?.rejected)}</b> rejected
      </span>
    </div>
  );
}

function ChildTable({
  kind,
  rows,
  onEdit,
  onDelete,
  onNew,
}: {
  kind: "features" | "releases";
  rows: CatalogEntry[];
  /** Absent when the person may not edit: the action is then not offered. */
  onEdit?: (row: CatalogEntry) => void;
  /** Absent when the person may not delete: the action is then not offered. */
  onDelete?: (row: CatalogEntry) => void;
  /** Absent when the person may not create one: the action is then not offered. */
  onNew?: () => void;
}) {
  const label = labels[kind];
  const acting = !!(onEdit || onDelete);
  return (
    <Panel
      title={label + "s"}
      description={
        kind === "features"
          ? "Features belong to this project and can span several releases."
          : "Releases belong to this project; any feature can be delivered in any release."
      }
      actions={
        onNew && (
          <button className="btn sm" onClick={onNew}>
            <Plus aria-hidden />
            New {label.toLowerCase()}
          </button>
        )
      }
      bodyClass="tbl-wrap"
    >
      {rows.length ? (
        <table className="tbl">
          <thead>
            <tr>
              <th>Name</th>
              <th>Description</th>
              <th className="num">Requirements</th>
              <th className="num">Approved</th>
              <th className="num">Pending</th>
              <th>Updated</th>
              {acting && (
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r[keys[kind]]}>
                <td>
                  <b style={{ fontWeight: 500 }}>{r.name}</b>
                </td>
                <td className="t2">{r.description || "—"}</td>
                <td className="num tnum">{figure(r.counts?.total)}</td>
                <td className="num tnum">{figure(r.counts?.approved)}</td>
                <td className="num tnum">{figure(r.counts?.pending)}</td>
                <td className="meta nowrap">{shortDate(r.updated_at)}</td>
                {acting && (
                  <td className="num">
                    <div className="row" style={{ justifyContent: "flex-end" }}>
                      {onEdit && (
                        <button className="btn sm ghost" aria-label={"Edit " + r.name} onClick={() => onEdit(r)}>
                          <Pencil aria-hidden />
                          Edit
                        </button>
                      )}
                      {onDelete && (
                        <button className="btn sm danger" aria-label={"Delete " + r.name} onClick={() => onDelete(r)}>
                          <Trash2 aria-hidden />
                          Delete
                        </button>
                      )}
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty icon={Folder} title={"No " + label.toLowerCase() + "s yet"}>
          {onNew ? "Create one to use it as generation context." : "Ask an administrator to add one."}
        </Empty>
      )}
    </Panel>
  );
}

function ProjectRequirements({
  project,
  onReview,
}: {
  project: string;
  onReview: (session?: string) => void;
}) {
  const [rows, setRows] = useState<RecordItem[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api<RecordItem[]>("/requirements?project_id=" + encodeURIComponent(project))
      .then((r) => live && setRows(r))
      .catch((e) => live && setError(errorMessage(e)));
    return () => {
      live = false;
    };
  }, [project]);
  if (error) return <Note tone="bad" role="alert">{error}</Note>;
  if (!rows) return <p className="meta">Loading requirements…</p>;
  return (
    <Panel
      title="Requirements"
      description={rows.length + " requirements generated for this project"}
      actions={
        <button className="btn sm" onClick={() => onReview()}>
          <ClipboardList aria-hidden />
          Open in Review
        </button>
      }
      bodyClass="tbl-wrap"
    >
      {rows.length ? (
        <table className="tbl">
          <thead>
            <tr>
              <th>ID</th>
              <th>Title</th>
              <th>Version</th>
              <th>Status</th>
              <th>Alignment</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.requirement_id}>
                <td className="mono nowrap">{visibleNumber(r)}</td>
                <td>{r.title}<div className="meta">{r.session_title || "Untitled analysis"}</div></td>
                <td className="tnum">v{r.version}</td>
                <td>
                  <Status value={r.status} />
                </td>
                <td>
                  <AlignmentBar score={alignmentOf(r)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty icon={ClipboardList} title="No requirements yet">
          Generate requirements with this project as context.
        </Empty>
      )}
    </Panel>
  );
}

function ProjectAnalyses({ project, onReview }: { project: string; onReview: (session: string) => void }) {
  const [rows, setRows] = useState<Session[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api<Session[]>("/analyses?project_id=" + encodeURIComponent(project))
      .then((r) => live && setRows(r))
      .catch((e) => live && setError(errorMessage(e)));
    return () => {
      live = false;
    };
  }, [project]);
  if (error) return <Note tone="bad" role="alert">{error}</Note>;
  if (!rows) return <p className="meta">Loading analyses…</p>;
  return (
    <Panel title="Analysis History" description={rows.length + " analyses for this project"} bodyClass="tbl-wrap">
      {rows.length ? (
        <table className="tbl">
          <thead>
            <tr>
              <th>Analysis</th>
              <th>Created</th>
              <th>Status</th>
              <th className="num">Sources</th>
              <th className="num">Requirements</th>
              <th>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.session_id}>
                <td>{s.session_title || "Untitled analysis"}</td>
                <td className="meta nowrap">{shortDate(s.created_at)}</td>
                <td>
                  <Status value={s.status} />
                </td>
                <td className="num tnum">{s.source_count}</td>
                <td className="num tnum">{s.status === "completed" ? s.count : "—"}</td>
                <td className="num">
                  {s.status === "completed" && (
                    <button className="btn sm ghost" onClick={() => onReview(s.session_id)}>
                      Review
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty icon={HistoryIcon} title="No analyses yet" />
      )}
    </Panel>
  );
}

export function Projects({
  selected,
  onSelect,
  onRemoved,
  onGenerate,
  onReview,
  content = true,
  can = canAnything,
  homes = anyHome,
}: {
  /** False for an administrator without content access: metadata and lifecycle only. */
  content?: boolean;
  /** The "Create", "New", "Edit" and "Delete" actions are offered only for what the person may do. */
  can?: Can;
  /** Where a new project may be created: the portfolios offered by the New project form. */
  homes?: ProjectHomes;
  selected: string;
  onSelect: (id: string) => void;
  /** A feature or release was deleted; pages must stop using it as their context. */
  onRemoved?: (kind: "features" | "releases", id: string) => void;
  onGenerate: (c: Context) => void;
  onReview: (c: Context, session?: string) => void;
}) {
  const { catalog, error, loading } = useCatalog();
  const [q, setQ] = useState("");
  const [order, setOrder] = useState("name");
  const [tab, setTab] = useState("overview");
  const [editing, setEditing] = useState<Editing | null>(null);
  const toast = useToast();
  const project = catalog.projects.find((p) => p.project_id === selected);
  const features = catalog.features.filter((f) => f.project_id === selected);
  const releases = catalog.releases.filter((r) => r.project_id === selected);
  const rows = useMemo(
    () =>
      catalog.projects
        .filter((p) => (p.name + " " + p.description).toLowerCase().includes(q.toLowerCase()))
        .sort((a, b) =>
          order === "pending"
            ? (b.counts?.pending ?? 0) - (a.counts?.pending ?? 0)
            : order === "total"
              ? (b.counts?.total ?? 0) - (a.counts?.total ?? 0)
              : order === "updated"
                ? String(b.updated_at ?? "").localeCompare(String(a.updated_at ?? ""))
                : a.name.localeCompare(b.name),
        ),
    [catalog.projects, q, order],
  );
  const base = { ...emptyContext, project_id: selected };
  // The server asks for projects.update to edit and projects.delete to delete, for a project and for
  // its features and releases alike.
  const mayEdit = can(editPermission);
  const mayDelete = can(deletePermission);
  return (
    <>
      <PageHeader
        title="Projects"
        description={content ? "Projects own their features and releases. Select one to manage its metadata and requirements." : "Project metadata and lifecycle. Requirement content is available only to people assigned to a project."}
        actions={
          can(creating.projects) && (
            <button
              className="btn primary"
              onClick={() => setEditing({ kind: "projects", name: "", description: "" })}
            >
              <FolderPlus aria-hidden />
              Create New Project
            </button>
          )
        }
      />
      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            {error}
          </Note>
        </div>
      )}
      <Panel
        title="All projects"
        description={catalog.projects.length + " projects"}
        actions={
          <div className="filters">
            <label className="search">
              <Search className="ic" aria-hidden />
              <input aria-label="Search projects" placeholder="Search projects" value={q} onChange={(e) => setQ(e.target.value)} />
            </label>
            <select className="select" aria-label="Sort projects" value={order} onChange={(e) => setOrder(e.target.value)}>
              <option value="name">Sort: Name</option>
              <option value="updated">Sort: Recently updated</option>
              {content && <option value="pending">Sort: Most pending</option>}
              {content && <option value="total">Sort: Most requirements</option>}
            </select>
          </div>
        }
        bodyClass="tbl-wrap"
        className="mb"
      >
        {loading ? (
          <div className="panel-b">
            <div className="skel" />
          </div>
        ) : rows.length ? (
          <table className="tbl">
            <thead>
              <tr>
                <th>Project</th>
                <th className="num">Features</th>
                <th className="num">Releases</th>
                {content && <th className="num">Requirements</th>}
                {content && <th className="num">Approved</th>}
                {content && <th className="num">Pending</th>}
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr key={p.project_id} className={p.project_id === selected ? "sel" : ""}>
                  <td>
                    <button className="rowlink" aria-pressed={p.project_id === selected} onClick={() => { onSelect(p.project_id); setTab("overview"); }}>
                      {p.name}
                    </button>
                    <span className="meta">Updated {shortDate(p.updated_at)}</span>
                  </td>
                  <td className="num tnum">{p.counts?.features ?? 0}</td>
                  <td className="num tnum">{p.counts?.releases ?? 0}</td>
                  {content && <td className="num tnum">{figure(p.counts?.total)}</td>}
                  {content && <td className="num tnum">{figure(p.counts?.approved)}</td>}
                  {content && <td className="num tnum">{figure(p.counts?.pending)}</td>}
                  <td className="num nowrap">
                    <div className="row" style={{ justifyContent: "flex-end" }}>
                      {content && (
                        <button className="btn sm ghost" onClick={() => onGenerate({ ...emptyContext, project_id: p.project_id })}>
                          <WandSparkles aria-hidden />
                          Generate
                        </button>
                      )}
                      {mayDelete && (
                        <button
                          className="btn sm danger"
                          aria-label={"Delete " + p.name}
                          onClick={() =>
                            setEditing({
                              kind: "projects",
                              id: p.project_id,
                              name: p.name,
                              description: p.description,
                              deleting: true,
                            })
                          }
                        >
                          <Trash2 aria-hidden />
                          Delete
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty
            icon={Folder}
            title={q ? "No matching projects" : "No projects yet"}
            action={
              !q &&
              can(creating.projects) && (
                <button className="btn primary" onClick={() => setEditing({ kind: "projects", name: "", description: "" })}>
                  Create New Project
                </button>
              )
            }
          >
            {q
              ? "Adjust the search."
              : can(creating.projects)
                ? "Create a project to organize features, releases and requirements."
                : "Ask an administrator to create a project or to give you access to one."}
          </Empty>
        )}
      </Panel>
      {project && (
        <section className="panel" aria-label={project.name + " workspace"}>
          <div className="panel-h">
            <Folder aria-hidden />
            <div className="grow">
              <h2 className="sh">{project.name}</h2>
              <p className="meta">{project.description || "No description"}</p>
            </div>
            {mayEdit && (
              <button
                className="btn sm"
                onClick={() =>
                  setEditing({ kind: "projects", id: project.project_id, name: project.name, description: project.description })
                }
              >
                <Pencil aria-hidden />
                Edit project
              </button>
            )}
            {content && (
              <button className="btn sm primary" onClick={() => onGenerate(base)}>
                <WandSparkles aria-hidden />
                Generate
              </button>
            )}
          </div>
          <div className="tabs" role="tablist" style={{ padding: "0 12px" }}>
            {tabs.filter((t) => content || !["requirements", "history"].includes(t.id)).map((t) => (
              <button
                key={t.id}
                role="tab"
                aria-selected={tab === t.id}
                className={"tab" + (tab === t.id ? " on" : "")}
                onClick={() => setTab(t.id)}
              >
                {t.label}
                {t.soon && <span className="soon">Soon</span>}
              </button>
            ))}
          </div>
          <div className="panel-b stack-v" role="tabpanel">
            {tab === "overview" && (
              <>
                {content && <Counts counts={project.counts} />}
                <div className="lower">
                  <Panel title="Features" description={features.length + (features.length === 1 ? " feature" : " features")} bodyClass="">
                    <ul className="mini-list">
                      {features.map((f) => (
                        <li key={f.feature_id}>
                          <span className="grow">{f.name}</span>
                          {content && <span className="meta">{figure(f.counts?.total)} req.</span>}
                        </li>
                      ))}
                      {!features.length && <li className="meta">No features yet</li>}
                    </ul>
                  </Panel>
                  <Panel title="Releases" description={releases.length + (releases.length === 1 ? " release" : " releases")} bodyClass="">
                    <ul className="mini-list">
                      {releases.map((r) => (
                        <li key={r.release_id}>
                          <span className="grow">{r.name}</span>
                          {content && <span className="meta">{figure(r.counts?.total)} req.</span>}
                        </li>
                      ))}
                      {!releases.length && <li className="meta">No releases yet</li>}
                    </ul>
                  </Panel>
                </div>
                <dl className="kv">
                  {content && (
                    <>
                      <dt>Completed analyses</dt>
                      <dd>{figure(project.counts?.analyses)}</dd>
                      <dt>Failed analyses</dt>
                      <dd>{figure(project.counts?.failed)}</dd>
                    </>
                  )}
                  <dt>Created</dt>
                  <dd>{shortDate(project.created_at)}</dd>
                </dl>
              </>
            )}
            {tab === "features" && (
              <ChildTable
                kind="features"
                rows={features}
                onNew={can(creating.features) ? () => setEditing({ kind: "features", name: "", description: "", project_id: selected }) : undefined}
                onEdit={mayEdit ? (r) => setEditing({ kind: "features", id: r.feature_id, name: r.name, description: r.description }) : undefined}
                onDelete={
                  mayDelete
                    ? (r) =>
                        setEditing({
                          kind: "features",
                          id: r.feature_id,
                          name: r.name,
                          description: r.description,
                          deleting: true,
                        })
                    : undefined
                }
              />
            )}
            {tab === "releases" && (
              <ChildTable
                kind="releases"
                rows={releases}
                onNew={can(creating.releases) ? () => setEditing({ kind: "releases", name: "", description: "", project_id: selected }) : undefined}
                onEdit={mayEdit ? (r) => setEditing({ kind: "releases", id: r.release_id, name: r.name, description: r.description }) : undefined}
                onDelete={
                  mayDelete
                    ? (r) =>
                        setEditing({
                          kind: "releases",
                          id: r.release_id,
                          name: r.name,
                          description: r.description,
                          deleting: true,
                        })
                    : undefined
                }
              />
            )}
            {content && tab === "requirements" && <ProjectRequirements project={selected} onReview={(s) => onReview(base, s)} />}
            {content && tab === "history" && <ProjectAnalyses project={selected} onReview={(s) => onReview(base, s)} />}
            {tabs.find((t) => t.id === tab)?.soon && (
              <Empty icon={Folder} title={tabs.find((t) => t.id === tab)!.label + " · planned capability"}>
                This project area is planned and not available in this release. No content is shown
                because none exists yet.
              </Empty>
            )}
          </div>
        </section>
      )}
      {!project && catalog.projects.length > 0 && (
        <p className="meta">Select a project to manage its features, releases and requirements.</p>
      )}
      {editing && (
        <Editor
          editing={editing}
          // A project is confirmed by its own name, which may not be the selected project's.
          projectName={editing.kind === "projects" ? editing.name : (project?.name ?? "")}
          homes={homes}
          canDelete={mayDelete}
          onClose={() => setEditing(null)}
          onDeleted={() => {
            if (editing.kind === "projects") {
              if (editing.id === selected) onSelect("");
            } else if (editing.id) {
              onRemoved?.(editing.kind, editing.id);
            }
            toast.show("Deleted " + editing.name);
            setEditing(null);
          }}
          onSaved={(row) => {
            if (editing.kind === "projects" && !editing.id) onSelect(row.project_id);
            toast.show((editing.id ? "Saved " : "Created ") + row.name);
            setEditing(null);
          }}
        />
      )}
      {toast.node}
    </>
  );
}
