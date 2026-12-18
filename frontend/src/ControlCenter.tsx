import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  FolderKanban,
  Hourglass,
  ListChecks,
  Network,
  Plug,
  Plus,
  ShieldCheck,
  Sparkles,
  Users,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import { canAnything, type Can } from "./access/model";
import type { Page } from "./api";
import { creating, emptyContext, figure, useAccess, useCatalog, type Context } from "./Projects";
import { Empty, Note, PageHeader, Panel, Soon, Spinner, Status } from "./ui";

type Action = { tone: string; icon: LucideIcon; title: string; text: string; act: string; run: () => void };

export function ControlCenter({
  go,
  openProject,
  startIn,
  can = canAnything,
}: {
  go: (p: Page) => void;
  openProject: (id: string) => void;
  startIn: (c: Context) => void;
  /** Creating a project is offered only to someone who may do it. */
  can?: Can;
}) {
  const { catalog, error, loading, reload } = useCatalog();
  const access = useAccess();
  const projects = catalog.projects;
  // A failed request is never reported as an empty workspace, and figures the server withheld
  // (no permission to read requirements in any visible project) are a dash, not zero.
  const noAccess = !error && access?.pending_access === true;
  const sum = (k: string) => projects.reduce((n, p) => n + (p.counts?.[k] ?? 0), 0);
  const total = (k: string): number | string =>
    error || noAccess ? "–" : projects.length && !projects.some((p) => p.counts?.[k] !== undefined) ? "–" : sum(k);
  const metrics: [LucideIcon, string, number | string][] = [
    [FolderKanban, "Total projects", error || noAccess ? "–" : projects.length],
    [ListChecks, "Total requirements", total("total")],
    [Hourglass, "Pending review", total("pending")],
    [CheckCircle2, "Approved", total("approved")],
  ];
  const actions: Action[] = [];
  if (sum("pending"))
    actions.push({
      tone: "warn",
      icon: ClipboardCheck,
      title: `${sum("pending")} requirement${sum("pending") === 1 ? "" : "s"} awaiting review`,
      text: "Check them against their source evidence.",
      act: "Review",
      run: () => go("review"),
    });
  if (sum("active"))
    actions.push({
      tone: "info",
      icon: Activity,
      title: `${sum("active")} analys${sum("active") === 1 ? "is" : "es"} in progress`,
      text: "Progress is shown in Analysis History.",
      act: "View",
      run: () => go("history"),
    });
  if (sum("failed"))
    actions.push({
      tone: "bad",
      icon: XCircle,
      title: `${sum("failed")} failed analys${sum("failed") === 1 ? "is" : "es"}`,
      text: "Open the analysis to see the error and retry.",
      act: "View",
      run: () => go("history"),
    });
  for (const p of projects) {
    const missing = [
      !p.counts?.features && "features",
      !p.counts?.releases && "releases",
    ].filter(Boolean);
    if (missing.length)
      actions.push({
        tone: "neu",
        icon: AlertTriangle,
        title: `${p.name} has no ${missing.join(" or ")}`,
        text: "Add them before generating requirements for this project.",
        act: "Set up",
        run: () => openProject(p.project_id),
      });
  }

  return (
    <>
      <PageHeader
        title="Control Center"
        description="Workspace overview from live project, analysis and requirement data."
      />
      {error && (
        <div className="mb">
          <Note tone="bad" role="alert">
            Workspace data could not be loaded: {error} The figures below are unavailable, not zero.{" "}
            <button type="button" className="btn sm" onClick={reload}>
              Retry
            </button>
          </Note>
        </div>
      )}
      {noAccess && (
        <div className="mb">
          <Note tone="warn" role="status">
            {access?.migration_required
              ? "Your account has no access assigned yet. Your workspace is waiting for an administrator to apply the access migration, so no projects are shown."
              : "Your account has no access assigned yet. Ask an administrator to grant you access to a project."}
          </Note>
        </div>
      )}
      <section className="metrics" aria-label="Workspace metrics">
        {metrics.map(([Icon, label, value]) => (
          <div className="metric" key={label}>
            <span className="m-l">
              <Icon aria-hidden />
              {label}
            </span>
            <span className={"m-v" + (loading || value === "–" ? " m-na" : "")}>{loading ? "Loading…" : value}</span>
          </div>
        ))}
      </section>
      <section className="panel qa" aria-label="Quick actions">
        {can(creating.projects) && (
          <button type="button" className="btn primary" onClick={() => go("projects")}>
            <Plus aria-hidden />
            Create New Project
          </button>
        )}
        <button type="button" className="btn" onClick={() => go("generate")}>
          <Sparkles aria-hidden />
          Generate Requirements
        </button>
        <button type="button" className="btn" onClick={() => go("review")}>
          <ClipboardCheck aria-hidden />
          Review Requirements
        </button>
        <span className="qa-sep" aria-hidden />
        <button type="button" className="btn ghost" disabled>
          <Users aria-hidden />
          Manage Users &amp; Roles
          <Soon />
        </button>
        <button type="button" className="btn ghost" disabled>
          <Plug aria-hidden />
          Manage Integrations
          <Soon />
        </button>
      </section>

      <div className="cc-grid">
        <Panel title="Admin action center" description="Derived from current workspace data." bodyClass="">
          {loading ? (
            <div className="panel-b">
              <Spinner label="Loading…" />
            </div>
          ) : error || noAccess ? (
            <Empty icon={AlertTriangle} title="Actions unavailable">
              {error ? "Workspace data could not be loaded." : "No access has been assigned to this account yet."}
            </Empty>
          ) : actions.length ? (
            <ul className="act-list">
              {actions.slice(0, 8).map((a) => (
                <li key={a.title}>
                  <span className={"act-ic " + a.tone} aria-hidden>
                    <a.icon />
                  </span>
                  <div className="grow">
                    <p className="act-t">{a.title}</p>
                    <p className="meta">{a.text}</p>
                  </div>
                  <button type="button" className="btn sm" onClick={a.run}>
                    {a.act}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <Empty icon={CheckCircle2} title="No actions needed">
              Nothing is waiting for review and every project is set up.
            </Empty>
          )}
        </Panel>

        <Panel
          title="Project provisioning"
          className="cc-projects"
          bodyClass=""
          actions={
            <button type="button" className="btn sm" onClick={() => go("projects")}>
              All projects
            </button>
          }
        >
          {loading ? (
            <div className="panel-b">
              <Spinner label="Loading projects…" />
            </div>
          ) : error || noAccess ? (
            <Empty icon={AlertTriangle} title={error ? "Projects unavailable" : "No access assigned"}>
              {error
                ? "The project list could not be loaded, so this is not an empty workspace."
                : "Projects appear here once an administrator grants you access."}
            </Empty>
          ) : projects.length === 0 ? (
            <Empty
              icon={FolderKanban}
              title="No projects yet"
              action={
                can(creating.projects) && (
                  <button type="button" className="btn primary" onClick={() => go("projects")}>
                    <Plus aria-hidden />
                    Create New Project
                  </button>
                )
              }
            >
              {can(creating.projects)
                ? "Create a project, then add its features and releases."
                : "Ask an administrator to create a project or to give you access to one."}
            </Empty>
          ) : (
            <div className="tbl-wrap">
              <table className="tbl">
                <caption className="sr-only">Project provisioning</caption>
                <thead>
                  <tr>
                    <th>Project</th>
                    <th className="num">Features</th>
                    <th className="num">Releases</th>
                    <th className="num">Requirements</th>
                    <th className="num">Approved</th>
                    <th className="num">Pending</th>
                    <th>Setup</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {projects.map((p) => {
                    const c = p.counts ?? {};
                    const ready = !!c.features && !!c.releases;
                    return (
                      <tr key={p.project_id}>
                        <td>
                          <button
                            type="button"
                            className="rowlink"
                            onClick={() => openProject(p.project_id)}
                          >
                            {p.name}
                          </button>
                          {p.description && <span className="meta">{p.description}</span>}
                        </td>
                        <td className="num">{c.features ?? 0}</td>
                        <td className="num">{c.releases ?? 0}</td>
                        <td className="num">{figure(c.total)}</td>
                        <td className="num">{figure(c.approved)}</td>
                        <td className="num">{figure(c.pending)}</td>
                        <td>
                          <Status
                            value={ready ? "Ready" : "Needs setup"}
                            tone={ready ? "ok" : "warn"}
                          />
                        </td>
                        <td>
                          <div className="row" style={{ justifyContent: "flex-end", flexWrap: "nowrap" }}>
                            <button
                              type="button"
                              className="btn sm"
                              onClick={() => openProject(p.project_id)}
                            >
                              Open
                            </button>
                            <button
                              type="button"
                              className="btn sm"
                              onClick={() => startIn({ ...emptyContext, project_id: p.project_id })}
                            >
                              Generate
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel title="Users & access" actions={<Soon />}>
          <div className="stack-v gap">
            <p className="t2">
              This installation uses one administrator account configured on the server. Sessions
              expire automatically and end on sign-out.
            </p>
            <Note>
              User invitations, roles and access reviews are planned. No other users exist.
            </Note>
          </div>
        </Panel>
      </div>

      <div className="lower">
        {(
          [
            [Plug, "Enterprise integrations", "Jira, Azure DevOps, GitHub and test management connections."],
            [Network, "Organization structure", "Business units, teams and project ownership."],
            [ShieldCheck, "Governance & AI policies", "Data handling, model usage and approval policies."],
            [Activity, "Activity & audit", "A searchable record of review decisions and system events."],
          ] as [LucideIcon, string, string][]
        ).map(([Icon, title, text]) => (
          <Panel key={title} title={title} icon={Icon} actions={<Soon />}>
            <p className="meta">{text} Planned; no data is shown because none exists yet.</p>
          </Panel>
        ))}
      </div>
    </>
  );
}
