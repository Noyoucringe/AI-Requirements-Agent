import { useCallback, useEffect, useMemo, useState } from "react";
import { UserPlus, Users } from "lucide-react";
import { api, errorMessage, json } from "../api";
import { Confirm, Empty, Note, PageHeader, Panel, Spinner, Status } from "../ui";
import type { AccessMe } from "../access/model";

export type Family = "organization_users" | "portfolio_users" | "project_users";

type Person = {
  kind?: string;
  id?: string;
  membership_id: string | null;
  account_id: string | null;
  name: string;
  email: string;
  role_id: string;
  role_label: string;
  scope_type: "organization" | "portfolio" | "project";
  scope_id: string;
  scope_name: string;
  status: string;
  permissions: string[];
  can: Record<string, boolean>;
};
type RoleInfo = { role_id: string; label: string; family: string; scope_types: string[]; assignable: boolean };

const FAMILY_TEXT: Record<Family, { title: string; scope: string }> = {
  organization_users: { title: "Organization users", scope: "organization" },
  portfolio_users: { title: "Portfolio users", scope: "portfolio" },
  project_users: { title: "Project users", scope: "project" },
};

type Op = "revoke" | "restore" | "remove_access";
const OP_TEXT: Record<Op, { label: string; path: (p: Person) => string; method: string; verb: string; danger?: boolean }> = {
  revoke: { label: "Revoke", path: (p) => `/access/memberships/${p.membership_id}/revoke`, method: "POST", verb: "revoke the access of" },
  restore: { label: "Restore", path: (p) => `/access/memberships/${p.membership_id}/restore`, method: "POST", verb: "restore the access of" },
  remove_access: {
    label: "Remove",
    path: (p) => (p.kind === "invitation" ? `/access/invitations/${p.id}` : `/access/memberships/${p.membership_id}`),
    method: "DELETE",
    verb: "remove",
    danger: true,
  },
};

/**
 * The people holding roles in one family, with the actions the server says the caller may take.
 * A button appears only when the server marked that action allowed; the server decides again.
 */
export function AccessPeople({
  family,
  me,
  title,
  description,
}: {
  family: Family;
  me: AccessMe;
  title?: string;
  description?: string;
}) {
  const [rows, setRows] = useState<Person[] | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [asking, setAsking] = useState<{ person: Person; op: Op } | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState("");

  const load = useCallback(() => {
    setError("");
    api<Person[]>(`/access/users?family=${family}`)
      .then(setRows)
      .catch((e) => {
        setRows(null);
        setError(errorMessage(e));
      });
  }, [family]);
  useEffect(load, [load]);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (rows ?? []).filter((r) => !needle || [r.name, r.email, r.role_label, r.scope_name].join(" ").toLowerCase().includes(needle));
  }, [rows, q]);

  const text = FAMILY_TEXT[family];
  const canAdd = (me.capabilities.organization.length > 0 || true) && family;

  async function run() {
    if (!asking) return;
    setBusy(true);
    try {
      const spec = OP_TEXT[asking.op];
      await api(spec.path(asking.person), { method: spec.method });
      setNotice(`${spec.label} done for ${asking.person.name || asking.person.email}.`);
      setAsking(null);
      load();
    } catch (e) {
      setError(errorMessage(e));
      setAsking(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title={title ?? text.title}
        description={description ?? `People holding ${text.scope}-level roles you are allowed to see.`}
        actions={
          <button className="btn primary" onClick={() => setAdding(true)}>
            <UserPlus aria-hidden /> Add access
          </button>
        }
      />
      {notice && <Note role="status">{notice}</Note>}
      {error && (
        <Note tone="bad" role="alert">
          {error}{" "}
          <button className="btn ghost" onClick={load}>
            Retry
          </button>
        </Note>
      )}
      <Panel
        title={`${text.title}${rows ? ` (${shown.length})` : ""}`}
        icon={Users}
        actions={
          <input
            className="input"
            style={{ maxWidth: 240 }}
            placeholder="Search name, email, role or scope"
            aria-label="Search people"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        }
        bodyClass="panel-b flush"
      >
        {rows === null && !error ? (
          <Spinner label="Loading people" />
        ) : shown.length === 0 && rows ? (
          <Empty title="Nobody to show">
            {rows.length === 0
              ? "No one holds a role you may see here yet. Access you add appears in this list."
              : "No one matches that search."}
          </Empty>
        ) : (
          <div className="tbl-wrap">
            <table className="tbl">
              <caption className="sr-only">{text.title}</caption>
              <thead>
                <tr>
                  <th>Person</th>
                  <th>Role</th>
                  <th>Scope</th>
                  <th>Status</th>
                  <th className="num">Permissions</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.membership_id ?? r.id}>
                    <td>
                      <b>{r.name || "—"}</b>
                      <div className="meta">{r.email}</div>
                    </td>
                    <td>{r.role_label}</td>
                    <td>
                      {r.scope_name}
                      <div className="meta">{r.scope_type}</div>
                    </td>
                    <td>
                      <Status value={r.status} />
                    </td>
                    <td className="num">{r.permissions.length}</td>
                    <td>
                      <div className="row gap-sm">
                        {(Object.keys(OP_TEXT) as Op[])
                          .filter((op) => r.can?.[op])
                          .map((op) => (
                            <button
                              key={op}
                              className={"btn ghost" + (OP_TEXT[op].danger ? " danger" : "")}
                              onClick={() => setAsking({ person: r, op })}
                            >
                              {OP_TEXT[op].label}
                            </button>
                          ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {asking && (
        <Confirm
          title={`${OP_TEXT[asking.op].label} access`}
          confirm={OP_TEXT[asking.op].label}
          danger={OP_TEXT[asking.op].danger || asking.op === "revoke"}
          busy={busy}
          onConfirm={run}
          onClose={() => setAsking(null)}
        >
          You are about to {OP_TEXT[asking.op].verb} {asking.person.name || asking.person.email} as {asking.person.role_label} on{" "}
          {asking.person.scope_name}. The change is recorded in the audit trail.
        </Confirm>
      )}
      {adding && canAdd && (
        <AddAccess
          family={family}
          me={me}
          onClose={() => setAdding(false)}
          onDone={(message) => {
            setAdding(false);
            setNotice(message);
            load();
          }}
        />
      )}
    </>
  );
}

function AddAccess({
  family,
  me,
  onClose,
  onDone,
}: {
  family: Family;
  me: AccessMe;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const [roles, setRoles] = useState<RoleInfo[] | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [roleId, setRoleId] = useState("");
  const [scopeId, setScopeId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api<RoleInfo[]>("/access/roles")
      .then((all) => {
        const usable = all.filter((r) => r.family === family && r.assignable);
        setRoles(usable);
        setRoleId(usable[0]?.role_id ?? "");
      })
      .catch((e) => setError(errorMessage(e)));
  }, [family]);

  const role = roles?.find((r) => r.role_id === roleId);
  const scopes = useMemo(() => {
    const out: { type: "organization" | "portfolio" | "project"; id: string; name: string }[] = [];
    if (role?.scope_types.includes("organization")) out.push({ type: "organization", id: me.organization.organization_id, name: me.organization.name });
    if (role?.scope_types.includes("portfolio"))
      for (const p of me.capabilities.portfolios) out.push({ type: "portfolio", id: p.portfolio_id, name: p.name });
    if (role?.scope_types.includes("project"))
      for (const p of me.capabilities.projects) out.push({ type: "project", id: p.project_id, name: p.name });
    return out;
  }, [role, me]);
  useEffect(() => setScopeId(scopes[0]?.id ?? ""), [scopes]);

  const scope = scopes.find((s) => s.id === scopeId);
  const ready = !!(name.trim() && /.+@.+\..+/.test(email) && role && scope);

  async function submit() {
    if (!role || !scope) return;
    setBusy(true);
    setError("");
    try {
      await api(
        "/access/users",
        json({ name: name.trim(), email: email.trim(), role_id: role.role_id, scope_type: scope.type, scope_id: scope.id }),
      );
      onDone(`Access granted to ${email.trim()} as ${role.label} on ${scope.name}.`);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Confirm title="Add access" confirm="Grant access" busy={busy} disabled={!ready} onConfirm={submit} onClose={onClose}>
      {roles === null && !error ? (
        <Spinner label="Loading roles" />
      ) : roles && roles.length === 0 ? (
        <Note tone="warn">Your roles do not let you grant access of this kind.</Note>
      ) : (
        <div className="stack-v gap-sm">
          <div className="field">
            <label htmlFor="acc-name">Name</label>
            <input id="acc-name" className="input" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="acc-email">Email</label>
            <input id="acc-email" className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="acc-role">Role</label>
            <select id="acc-role" className="select" value={roleId} onChange={(e) => setRoleId(e.target.value)}>
              {roles?.map((r) => (
                <option key={r.role_id} value={r.role_id}>
                  {r.label}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="acc-scope">Scope</label>
            <select id="acc-scope" className="select" value={scopeId} onChange={(e) => setScopeId(e.target.value)}>
              {scopes.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.type})
                </option>
              ))}
            </select>
          </div>
          <p className="meta">The role's standard permissions apply. The server decides whether you may grant this.</p>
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
