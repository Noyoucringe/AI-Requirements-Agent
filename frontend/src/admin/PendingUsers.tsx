import { useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCw, UserCheck } from "lucide-react";
import { api, errorMessage, json } from "../api";
import { usePoll } from "../access/poll";
import type { AccessMe } from "../access/model";
import { Confirm, Empty, Note, PageHeader, Panel, Spinner, Status } from "../ui";

export type PendingRow = {
  account_id: string;
  name: string;
  email: string;
  provider: string;
  registered_at: string | null;
  state: string;
  role_id: string | null;
  role_label: string | null;
  assignment: string;
  assigned_at: string | null;
};
type PendingPage = { items: PendingRow[]; total: number; pending: number; awaiting_workspace: number };
type RoleInfo = {
  role_id: string;
  label: string;
  description: string;
  scope_types: string[];
  assignable: boolean;
  presets: Record<string, string[]>;
};
type Scope = { scope_type: "organization" | "portfolio" | "project"; scope_id: string };

const PAGE = 25;
type View = "pending" | "assigned" | "all";
const STATE_TEXT: Record<string, string> = {
  pending_role: "Awaiting role",
  awaiting_assignment: "Role assigned, awaiting workspace",
  active: "Active",
  revoked: "Revoked",
  suspended: "Suspended",
};

/** Accounts that registered and are waiting for a role, with the means to assign one. */
export function PendingUsers({
  me,
  assignFor,
  clearAssign,
  openStructure,
}: {
  me: AccessMe;
  assignFor?: string;
  clearAssign?: () => void;
  openStructure?: () => void;
}) {
  const [view, setView] = useState<View>("pending");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<PendingPage | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [target, setTarget] = useState<PendingRow | null>(null);
  const query = `/access/pending?view=${view}&q=${encodeURIComponent(q.trim())}&limit=${PAGE}&skip=${page * PAGE}`;

  const poll = usePoll(
    () => api<PendingPage>(query),
    (next) => {
      setData(next);
      setError("");
    },
    { enabled: true, key: query, onError: (e) => setError(errorMessage(e)) },
  );
  // Load now whenever the filter, search text or page changes; the poller keeps it current.
  useEffect(() => {
    setData(null);
    poll();
  }, [query]); // eslint-disable-line react-hooks/exhaustive-deps

  // A notification asked for one person: open the form for them as soon as they are listed.
  useEffect(() => {
    if (!assignFor || !data) return;
    const row = data.items.find((r) => r.account_id === assignFor);
    if (row) {
      setTarget(row);
      clearAssign?.();
    } else if (data.total >= 0 && view !== "pending") {
      setView("pending");
    }
  }, [assignFor, data]); // eslint-disable-line react-hooks/exhaustive-deps

  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1;
  return (
    <>
      <PageHeader
        title="Pending users"
        description="People who signed in with Google and are waiting for an administrator to give them a role. Nobody can pick their own role."
        actions={
          <button className="btn" onClick={poll}>
            <RefreshCw aria-hidden /> Refresh
          </button>
        }
      />
      {notice && <Note role="status">{notice}</Note>}
      {error && (
        <Note tone="bad" role="alert">
          {error}{" "}
          <button className="btn ghost" onClick={poll}>
            Retry
          </button>
        </Note>
      )}
      <Panel
        title={`Registered accounts${data ? ` (${data.total})` : ""}`}
        icon={UserCheck}
        actions={
          <div className="row gap-sm">
            <select
              className="select"
              style={{ minWidth: 210 }}
              aria-label="Filter"
              value={view}
              onChange={(e) => {
                setView(e.target.value as View);
                setPage(0);
              }}
            >
              <option value="pending">Pending role assignment</option>
              <option value="assigned">Role assigned</option>
              <option value="all">All registered</option>
            </select>
            <input
              className="input"
              style={{ maxWidth: 240 }}
              placeholder="Search name or email"
              aria-label="Search pending users"
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setPage(0);
              }}
            />
          </div>
        }
        bodyClass="panel-b flush"
      >
        {data === null && !error ? (
          <Spinner label="Loading pending users" />
        ) : data && data.items.length === 0 ? (
          <Empty title={view === "pending" ? "Nobody is waiting" : "Nobody to show"}>
            {view === "pending"
              ? "When someone signs in for the first time they appear here and you are notified."
              : "No one matches this filter."}
          </Empty>
        ) : (
          <div className="tbl-wrap">
            <table className="tbl">
              <caption className="sr-only">Pending users</caption>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Verified email</th>
                  <th>Provider</th>
                  <th>Registered</th>
                  <th>Access</th>
                  <th>Role</th>
                  <th>
                    <span className="sr-only">Action</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data?.items.map((r) => (
                  <tr key={r.account_id}>
                    <td>
                      <b>{r.name}</b>
                    </td>
                    <td>{r.email}</td>
                    <td>{r.provider}</td>
                    <td>{r.registered_at ? new Date(r.registered_at).toLocaleString() : "—"}</td>
                    <td>
                      <Status value={STATE_TEXT[r.state] ?? r.state} />
                    </td>
                    <td>{r.role_label ?? r.assignment}</td>
                    <td>
                      {(r.state === "pending_role" || r.state === "awaiting_assignment") && (
                        <button className="btn primary sm" onClick={() => setTarget(r)}>
                          Assign Role
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && data.total > PAGE && (
          <div className="row gap-sm pager">
            <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span className="meta">
              Page {page + 1} of {pages}
            </span>
            <button className="btn sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
              Next
            </button>
          </div>
        )}
      </Panel>
      {target && (
        <AssignRole
          me={me}
          row={target}
          openStructure={openStructure}
          onClose={() => setTarget(null)}
          onDone={(message) => {
            setTarget(null);
            setNotice(message);
            poll();
          }}
        />
      )}
    </>
  );
}

/** The Super User role is never offered here: it is created only through the server bootstrap. */
const NOT_OFFERED = "organization_super_user";

export function AssignRole({
  me,
  row,
  onClose,
  onDone,
  openStructure,
}: {
  me: AccessMe;
  row: PendingRow;
  onClose: () => void;
  onDone: (message: string) => void;
  openStructure?: () => void;
}) {
  const [roles, setRoles] = useState<RoleInfo[] | null>(null);
  const [roleId, setRoleId] = useState(row.role_id ?? "");
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    api<RoleInfo[]>("/access/roles")
      .then((all) => {
        if (!live) return;
        const usable = all.filter((r) => r.assignable && r.role_id !== NOT_OFFERED);
        setRoles(usable);
        setRoleId((current) => (usable.some((r) => r.role_id === current) ? current : (row.role_id ?? usable[0]?.role_id ?? "")));
      })
      .catch((e) => live && setError(errorMessage(e)));
    return () => {
      live = false;
    };
  }, [row.role_id]);

  const role = roles?.find((r) => r.role_id === roleId);
  const options = useMemo(() => {
    const out: { key: string; scope: Scope; label: string; hint: string }[] = [];
    if (!role) return out;
    if (role.scope_types.includes("organization"))
      out.push({
        key: "organization:" + me.organization.organization_id,
        scope: { scope_type: "organization", scope_id: me.organization.organization_id },
        label: `Whole organization (${me.organization.name})`,
        hint: "View only",
      });
    if (role.scope_types.includes("portfolio"))
      for (const p of me.capabilities.portfolios)
        out.push({ key: "portfolio:" + p.portfolio_id, scope: { scope_type: "portfolio", scope_id: p.portfolio_id }, label: p.name, hint: "Portfolio" });
    if (role.scope_types.includes("project"))
      for (const p of me.capabilities.projects) {
        const portfolio = me.capabilities.portfolios.find((x) => x.portfolio_id === p.portfolio_id)?.name;
        out.push({
          key: "project:" + p.project_id,
          scope: { scope_type: "project", scope_id: p.project_id },
          label: p.name,
          hint: portfolio ? `Project · ${portfolio}` : "Project · no portfolio yet",
        });
      }
    return out;
  }, [role, me]);

  // A different role means different resources: nothing carries over from the previous choice.
  useEffect(() => setChosen({}), [roleId]);

  const single = role?.role_id === "portfolio_owner";
  const picked = options.filter((o) => chosen[o.key]);
  const permissions = useMemo(() => {
    const set = new Set<string>();
    for (const o of picked) for (const x of role?.presets[o.scope.scope_type] ?? []) set.add(x);
    return [...set].sort();
  }, [picked, role]);

  function toggle(key: string) {
    setChosen((c) => (single ? { [key]: !c[key] } : { ...c, [key]: !c[key] }));
  }

  async function submit() {
    if (!role) return;
    setBusy(true);
    setError("");
    try {
      await api(
        `/access/accounts/${row.account_id}/assign-role`,
        json({ role_id: role.role_id, scopes: picked.map((o) => o.scope) }),
      );
      onDone(
        picked.length
          ? `${row.name} is now a ${role.label} with access to ${picked.length} ${picked.length === 1 ? "resource" : "resources"}.`
          : `${row.name} now holds the ${role.label} role and is waiting for a workspace.`,
      );
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const none = role && options.length === 0;
  return (
    <Confirm
      title="Assign role"
      confirm="Assign Role & Activate"
      busy={busy}
      disabled={!role}
      onConfirm={submit}
      onClose={onClose}
    >
      {roles === null && !error ? (
        <Spinner label="Loading roles" />
      ) : roles && roles.length === 0 ? (
        <Note tone="warn">Your role does not let you assign roles.</Note>
      ) : (
        <div className="stack-v gap-sm assign">
          <dl className="pending-who">
            <div>
              <dt>Name</dt>
              <dd>{row.name}</dd>
            </div>
            <div>
              <dt>Verified email</dt>
              <dd>{row.email}</dd>
            </div>
            <div>
              <dt>Provider</dt>
              <dd>{row.provider}</dd>
            </div>
          </dl>
          <div className="field">
            <label htmlFor="assign-role">Role</label>
            <select id="assign-role" className="select" value={roleId} onChange={(e) => setRoleId(e.target.value)} disabled={!!row.role_id}>
              {roles?.map((r) => (
                <option key={r.role_id} value={r.role_id}>
                  {r.label}
                </option>
              ))}
            </select>
            {role && <p className="meta">{role.description}</p>}
          </div>
          {role && (
            <fieldset className="field">
              <legend>{single ? "Portfolio" : role.role_id === "organization_user" ? "Organization view or delegated scope" : "Projects"}</legend>
              {none ? (
                <Note tone="warn">
                  There is nothing to assign yet.{" "}
                  {openStructure && (
                    <button type="button" className="btn ghost sm" onClick={openStructure}>
                      Create a portfolio or project
                    </button>
                  )}
                </Note>
              ) : (
                <ul className="pick">
                  {options.map((o) => (
                    <li key={o.key}>
                      <label>
                        <input type={single ? "radio" : "checkbox"} name="scope" checked={!!chosen[o.key]} onChange={() => toggle(o.key)} />
                        <span>{o.label}</span>
                        <span className="meta">{o.hint}</span>
                      </label>
                    </li>
                  ))}
                </ul>
              )}
            </fieldset>
          )}
          {role && (
            <div className="summary" aria-label="Assignment summary">
              <b>Summary</b>
              <p>
                {role.label}
                {picked.length ? ` on ${picked.map((o) => o.label).join(", ")}` : " with no resource selected yet"}.
              </p>
              {role.role_id === "reviewer" && <p className="meta">Reviewing does not include approval authority; grant it separately if needed.</p>}
              {role.role_id === "project_member" && <p className="meta">Read-only access by default.</p>}
              {!picked.length && (
                <p className="meta">
                  Without a resource the person is told: “Your role has been assigned. Please wait for the administrator to assign your workspace.”
                </p>
              )}
              <p className="meta">
                {permissions.length} effective {permissions.length === 1 ? "permission" : "permissions"}
                {permissions.length ? `: ${permissions.join(", ")}` : ""}
              </p>
            </div>
          )}
        </div>
      )}
      {error && (
        <Note tone="bad" role="alert">
          {error}
        </Note>
      )}
    </Confirm>
  );
}

export const usePendingCount = (enabled: boolean, key: string) => {
  const [count, setCount] = useState<{ pending: number; waiting: number } | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => api<PendingPage>("/access/pending?view=pending&limit=1"), []);
  const poll = usePoll(
    load,
    (next) => {
      setCount({ pending: next.pending, waiting: next.awaiting_workspace });
      setError("");
    },
    { enabled, key, interval: 5000, onError: (e) => setError(errorMessage(e)) },
  );
  useEffect(() => {
    if (enabled) poll();
  }, [enabled, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return { count, error };
};
