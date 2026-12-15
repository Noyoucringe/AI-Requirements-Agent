import { useCallback, useEffect, useState } from "react";
import { ScrollText } from "lucide-react";
import { api, errorMessage } from "../api";
import { Empty, Note, PageHeader, Panel, Spinner } from "../ui";

type Event = {
  audit_id?: string;
  at: string;
  action: string;
  actor_account_id?: string;
  actor_role?: string;
  resource_type?: string | null;
  resource_id?: string | null;
  project_id?: string | null;
  detail?: string;
  outcome?: string;
};

/** The audit events the caller may read, newest first. Read-only: nothing here edits history. */
export function AuditTrail({ title = "Audit trail", description }: { title?: string; description?: string }) {
  const [rows, setRows] = useState<Event[] | null>(null);
  const [error, setError] = useState("");
  const [action, setAction] = useState("");

  const load = useCallback(() => {
    setError("");
    setRows(null);
    api<Event[]>(`/access/audit?limit=100${action ? "&action=" + encodeURIComponent(action) : ""}`)
      .then(setRows)
      .catch((e) => setError(errorMessage(e)));
  }, [action]);
  useEffect(load, [load]);

  return (
    <>
      <PageHeader title={title} description={description ?? "Changes to access and structure you are allowed to see. Read-only."} />
      {error && (
        <Note tone="bad" role="alert">
          {error}{" "}
          <button className="btn ghost" onClick={load}>
            Retry
          </button>
        </Note>
      )}
      <Panel
        title="Recent events"
        icon={ScrollText}
        actions={
          <input
            className="input"
            style={{ maxWidth: 220 }}
            placeholder="Filter by action, e.g. access."
            aria-label="Filter by action prefix"
            value={action}
            onChange={(e) => setAction(e.target.value)}
          />
        }
        bodyClass="panel-b flush"
      >
        {rows === null && !error ? (
          <Spinner label="Loading audit events" />
        ) : rows && rows.length === 0 ? (
          <Empty title="No events">Nothing matching is recorded in the scope you may see.</Empty>
        ) : (
          rows && (
            <div className="tbl-wrap">
              <table className="tbl">
                <caption className="sr-only">Audit events</caption>
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Action</th>
                    <th>By</th>
                    <th>Resource</th>
                    <th>Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={r.audit_id ?? i}>
                      <td className="nowrap">{new Date(r.at).toLocaleString()}</td>
                      <td>{r.action}</td>
                      <td>
                        {r.actor_role ? r.actor_role.replaceAll("_", " ") : "—"}
                        {r.actor_account_id && (
                          <div className="meta" title={r.actor_account_id}>
                            {r.actor_account_id.slice(0, 12)}…
                          </div>
                        )}
                      </td>
                      <td>
                        {[r.resource_type, r.resource_id].filter(Boolean).join(" ") || "—"}
                        {r.detail && <div className="meta">{r.detail}</div>}
                      </td>
                      <td>{r.outcome ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}
      </Panel>
    </>
  );
}
