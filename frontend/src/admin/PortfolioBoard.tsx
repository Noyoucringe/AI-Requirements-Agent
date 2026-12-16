import { cloneElement, useCallback, useEffect, useId, useRef, useState, type ReactElement } from "react";
import { FolderInput, FolderTree, GripVertical, Inbox, Layers, Plus } from "lucide-react";
import { api, errorMessage, json } from "../api";
import { Confirm, Empty, Note, PageHeader, Panel, Spinner, Status } from "../ui";

type Portfolio = {
  portfolio_id: string;
  name: string;
  status?: string;
  owner_name?: string | null;
  project_count?: number;
  can?: { update?: boolean };
};
type Structure = {
  clients: { client_id: string; name: string }[];
  business_units: { business_unit_id: string; name: string }[];
  portfolios: Portfolio[];
  can: { manage_structure: boolean; create_portfolio: boolean };
};
type Project = { project_id: string; name: string; portfolio_id: string | null; lifecycle_status?: string; permissions?: string[] };
type Who = { name: string; role_id: string };
type Access = { count: number; people: Who[] };
type Preview = {
  from: { portfolio_id: string; name: string } | null;
  to: { portfolio_id: string; name: string } | null;
  changed: boolean;
  access_ends: Access;
  access_begins: Access;
};
type Move = { project: Project; to: string | null; preview?: Preview; error?: string; busy?: boolean };

const UNASSIGNED = "";
const roleName = (id: string) => id.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

function accessLine(verb: string, a: Access) {
  if (!a.count) return null;
  const names = a.people.map((p) => `${p.name} (${roleName(p.role_id)})`).join(", ");
  return (
    <li>
      {verb} for {a.count} {a.count === 1 ? "person" : "people"} through the portfolio{names ? `: ${names}` : "."}
    </li>
  );
}

/**
 * Portfolios as cards and the projects inside them. A project is moved by dragging it onto a
 * portfolio (or the unassigned tray) or with its Move button, which also works from the keyboard and
 * on touch. Every move is previewed, confirmed and applied by the server; the screen changes only
 * after the server acknowledges, and a refusal is shown as the server worded it.
 */
export function PortfolioBoard({ title = "Portfolio board" }: { title?: string }) {
  const [structure, setStructure] = useState<Structure | null>(null);
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [move, setMove] = useState<Move | null>(null);
  const [creating, setCreating] = useState(false);
  const [over, setOver] = useState<string | null>(null);
  const dragged = useRef<string | null>(null);

  const load = useCallback(async () => {
    setError("");
    try {
      const [s, p] = await Promise.all([api<Structure>("/organization/structure"), api<Project[]>("/catalog/projects")]);
      setStructure(s);
      setProjects(p);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const portfolioIds = new Set(structure?.portfolios.map((p) => p.portfolio_id));
  const unassigned = (projects ?? []).filter((p) => !p.portfolio_id);
  const outOfView = (projects ?? []).filter((p) => p.portfolio_id && !portfolioIds.has(p.portfolio_id));
  const canMove = (p: Project) => !!p.permissions?.includes("projects.update");
  const nameOf = (id: string | null) => (id ? structure?.portfolios.find((p) => p.portfolio_id === id)?.name ?? "another portfolio" : "Unassigned");

  async function ask(project: Project, to: string | null) {
    if ((project.portfolio_id ?? null) === to) return;
    setNotice("");
    setMove({ project, to, busy: true });
    try {
      const query = to ? `?target=${encodeURIComponent(to)}` : "";
      const preview = await api<Preview>(`/catalog/projects/${project.project_id}/portfolio-move${query}`);
      setMove({ project, to, preview });
    } catch (e) {
      setMove({ project, to, error: errorMessage(e) });
    }
  }

  async function confirm() {
    if (!move?.preview) return;
    const { project, to } = move;
    setMove({ ...move, busy: true, error: undefined });
    try {
      const done = await api<{ portfolio_id: string | null; changed: boolean }>(
        `/catalog/projects/${project.project_id}/portfolio`,
        json({ portfolio_id: to, expected_portfolio_id: project.portfolio_id ?? null }),
      );
      // Only now, with the server's acknowledgement, does the board change.
      setProjects((all) => (all ?? []).map((p) => (p.project_id === project.project_id ? { ...p, portfolio_id: done.portfolio_id } : p)));
      setNotice(done.changed ? `"${project.name}" moved to ${nameOf(to)}.` : `"${project.name}" was already in ${nameOf(to)}.`);
      setMove(null);
      void load();
    } catch (e) {
      setMove({ ...move, busy: false, error: errorMessage(e) });
      void load();
    }
  }

  const drop = (to: string | null) => (e: React.DragEvent) => {
    e.preventDefault();
    setOver(null);
    const project = projects?.find((p) => p.project_id === (dragged.current || e.dataTransfer?.getData("text/plain")));
    dragged.current = null;
    if (project) void ask(project, to);
  };
  const zone = (key: string, to: string | null) => ({
    onDragOver: (e: React.DragEvent) => {
      if (!dragged.current) return;
      e.preventDefault();
      setOver(key);
    },
    onDragLeave: () => setOver((cur) => (cur === key ? null : cur)),
    onDrop: drop(to),
  });

  const chip = (p: Project) => (
    <li
      key={p.project_id}
      className="pf-chip"
      draggable={canMove(p)}
      aria-busy={move?.project.project_id === p.project_id && !!move.busy}
      onDragStart={(e) => {
        dragged.current = p.project_id;
        e.dataTransfer?.setData("text/plain", p.project_id);
        if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
      }}
      onDragEnd={() => {
        dragged.current = null;
        setOver(null);
      }}
    >
      {canMove(p) && <GripVertical className="pf-grip" aria-hidden />}
      <span className="grow pf-name">
        {p.name}
        {p.lifecycle_status && p.lifecycle_status !== "active" && <span className="meta"> · {p.lifecycle_status}</span>}
      </span>
      {move?.busy && move.project.project_id === p.project_id && <Spinner label="" />}
      {canMove(p) && (
        <button type="button" className="btn sm" aria-label={`Move ${p.name} to a portfolio`} onClick={() => setMove({ project: p, to: p.portfolio_id ?? UNASSIGNED, preview: undefined, error: undefined, busy: false })}>
          <FolderInput aria-hidden /> Move
        </button>
      )}
    </li>
  );

  return (
    <>
      <PageHeader
        title={title}
        description="Drag a project onto a portfolio, or use its Move button. Moving a project never changes its owner, requirements or memberships."
        actions={
          structure?.can.create_portfolio ? (
            <button type="button" className="btn primary" onClick={() => setCreating(true)}>
              <Plus aria-hidden /> New portfolio
            </button>
          ) : undefined
        }
      />
      {notice && <Note role="status">{notice}</Note>}
      {error && (
        <Note tone="bad" role="alert">
          {error}{" "}
          <button className="btn ghost" onClick={() => void load()}>
            Retry
          </button>
        </Note>
      )}
      {!structure && !projects && !error && <Spinner label="Loading portfolios and projects" />}
      {structure && projects && (
        <>
          <Panel
            title={`Unassigned projects (${unassigned.length})`}
            description="Projects that are not in any portfolio. Drop a project here to take it out of its portfolio."
            icon={Inbox}
          >
            <div className={"pf-drop" + (over === "tray" ? " over" : "")} role="region" aria-label="Unassigned projects" {...zone("tray", null)}>
              {unassigned.length === 0 ? <Empty title="All projects are assigned" /> : <ul className="pf-list">{unassigned.map(chip)}</ul>}
            </div>
          </Panel>
          {outOfView.length > 0 && (
            <Note>
              {outOfView.length} {outOfView.length === 1 ? "project is" : "projects are"} in a portfolio you cannot see and {outOfView.length === 1 ? "is" : "are"} not shown here.
            </Note>
          )}
          {structure.portfolios.length === 0 ? (
            <Panel title="Portfolios" icon={Layers}>
              <Empty
                title="No portfolios yet"
                action={
                  structure.can.create_portfolio ? (
                    <button type="button" className="btn primary" onClick={() => setCreating(true)}>
                      <Plus aria-hidden /> New portfolio
                    </button>
                  ) : undefined
                }
              >
                {structure.can.create_portfolio ? "Create a portfolio, then drag projects into it." : "Nobody has created a portfolio you may see."}
              </Empty>
            </Panel>
          ) : (
            <div className="pf-grid">
              {structure.portfolios.map((pf) => {
                const inside = projects.filter((p) => p.portfolio_id === pf.portfolio_id);
                return (
                  <section key={pf.portfolio_id} className="panel pf-card" aria-label={`Portfolio ${pf.name}`}>
                    <div className="panel-h">
                      <FolderTree aria-hidden />
                      <div className="grow">
                        <h2 className="sh">{pf.name}</h2>
                        <p className="meta">Owner: {pf.owner_name ?? "unassigned"}</p>
                      </div>
                      <Status value={pf.status ?? "active"} />
                    </div>
                    <div
                      className={"pf-drop" + (over === pf.portfolio_id ? " over" : "")}
                      role="region"
                      aria-label={`Projects in ${pf.name}`}
                      {...zone(pf.portfolio_id, pf.portfolio_id)}
                    >
                      {inside.length === 0 ? <p className="meta">No projects in this portfolio. Drop one here.</p> : <ul className="pf-list">{inside.map(chip)}</ul>}
                    </div>
                  </section>
                );
              })}
            </div>
          )}
        </>
      )}
      {move && <MoveDialog move={move} portfolios={structure?.portfolios ?? []} nameOf={nameOf} onTarget={(to) => void ask(move.project, to)} onConfirm={() => void confirm()} onClose={() => setMove(null)} />}
      {creating && structure && (
        <NewPortfolio
          structure={structure}
          onClose={() => setCreating(false)}
          onDone={(text) => {
            setCreating(false);
            setNotice(text);
            void load();
          }}
        />
      )}
    </>
  );
}

function MoveDialog({
  move,
  portfolios,
  nameOf,
  onTarget,
  onConfirm,
  onClose,
}: {
  move: Move;
  portfolios: Portfolio[];
  nameOf: (id: string | null) => string;
  onTarget: (to: string | null) => void;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const { project, to, preview, error, busy } = move;
  const choosing = !preview && !busy && !error;
  const here = project.portfolio_id ?? null;
  return (
    <Confirm
      title={choosing ? `Move ${project.name}` : `Move ${project.name} to ${nameOf(to)}?`}
      confirm={choosing ? "Choose a destination" : "Move project"}
      busy={!!busy}
      disabled={choosing || !preview?.changed}
      onConfirm={onConfirm}
      onClose={onClose}
    >
      <div className="stack-v gap-sm">
        <Field label="Move to portfolio"><select
            className="select"
            value={to ?? UNASSIGNED}
            disabled={!!busy}
            onChange={(e) => onTarget(e.target.value || null)}
          >
            <option value={UNASSIGNED}>Unassigned (no portfolio)</option>
            {portfolios.map((p) => (
              <option key={p.portfolio_id} value={p.portfolio_id}>
                {p.name}
                {p.portfolio_id === here ? " (current)" : ""}
              </option>
            ))}
          </select></Field>
        {busy && !preview && <Spinner label="Checking what this changes" />}
        {error && (
          <Note tone="bad" role="alert">
            {error}
          </Note>
        )}
        {preview && !preview.changed && <Note>This project is already there.</Note>}
        {preview?.changed && (
          <>
            <p>
              From <b>{preview.from?.name ?? "Unassigned"}</b> to <b>{preview.to?.name ?? "Unassigned"}</b>. Ownership, requirements, revisions, evidence and
              existing memberships are not changed.
            </p>
            {preview.access_ends.count || preview.access_begins.count ? (
              <Note tone="warn">
                Who reaches this project through portfolio memberships changes:
                <ul className="pf-impact">
                  {accessLine("Access ends", preview.access_ends)}
                  {accessLine("Access begins", preview.access_begins)}
                </ul>
                Access given directly on the project stays as it is.
              </Note>
            ) : (
              <p className="meta">No one's portfolio-level access to this project changes.</p>
            )}
          </>
        )}
      </div>
    </Confirm>
  );
}

function NewPortfolio({ structure, onClose, onDone }: { structure: Structure; onClose: () => void; onDone: (text: string) => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [client, setClient] = useState("");
  const [unit, setUnit] = useState("");
  const [owner, setOwner] = useState("");
  const [ownerEmail, setOwnerEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ownerHalf = !!owner.trim() !== !!ownerEmail.trim();
  const ready = !!name.trim() && !ownerHalf;

  async function submit() {
    setBusy(true);
    setError("");
    let made: { portfolio_id: string } | null = null;
    try {
      made = await api<{ portfolio_id: string }>(
        "/organization/portfolios",
        json({ name: name.trim(), description: description.trim(), client_id: client || null, business_unit_id: unit || null }),
      );
      if (owner.trim() && ownerEmail.trim()) {
        await api(`/organization/portfolios/${made.portfolio_id}/owner`, json({ name: owner.trim(), email: ownerEmail.trim() }));
      }
      onDone(`Portfolio "${name.trim()}" created${owner.trim() ? ` with ${owner.trim()} as owner` : ""}.`);
    } catch (e) {
      setBusy(false);
      setError(
        made
          ? `Portfolio "${name.trim()}" was created, but the owner could not be assigned: ${errorMessage(e)} Assign the owner from the portfolio later.`
          : errorMessage(e),
      );
    }
  }

  return (
    <Confirm title="New portfolio" confirm="Create portfolio" busy={busy} disabled={!ready} onConfirm={() => void submit()} onClose={onClose}>
      <div className="stack-v gap-sm">
        <Field label="Portfolio name"><input className="input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Description (optional)"><input className="input" value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
        {structure.clients.length > 0 && (
          <Field label="Customer (optional)"><select className="select" value={client} onChange={(e) => setClient(e.target.value)}>
              <option value="">None</option>
              {structure.clients.map((c) => (
                <option key={c.client_id} value={c.client_id}>
                  {c.name}
                </option>
              ))}
            </select></Field>
        )}
        {structure.business_units.length > 0 && (
          <Field label="Business unit (optional)"><select className="select" value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="">None</option>
              {structure.business_units.map((u) => (
                <option key={u.business_unit_id} value={u.business_unit_id}>
                  {u.name}
                </option>
              ))}
            </select></Field>
        )}
        <Field label="Owner name (optional)"><input className="input" value={owner} onChange={(e) => setOwner(e.target.value)} /></Field>
        <Field label="Owner email (optional)"><input className="input" type="email" value={ownerEmail} onChange={(e) => setOwnerEmail(e.target.value)} /></Field>
        {ownerHalf && <p className="meta">Give both a name and an email, or neither.</p>}
        {error && (
          <Note tone="bad" role="alert">
            {error}
          </Note>
        )}
      </div>
    </Confirm>
  );
}

function Field({ label, children }: { label: string; children: ReactElement<{ id?: string }> }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {cloneElement(children, { id })}
    </div>
  );
}
