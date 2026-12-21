import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage, json } from "../api";
import { usePoll } from "../access/poll";
import { Note, Panel, Status } from "../ui";

const BASE = "/api/functional-tests/access";
export const SENT = "Your request to access the AI Functional Testing Agent has been sent to the Super User. Please wait for approval.";

export type ProjectAccess = {
  project_id: string;
  name: string;
  state: "default" | "granted" | "none" | "pending" | "rejected" | "revoked";
  request_id: string | null;
  decision_reason: string;
  can_request: boolean;
};
export type AccessStatus = { default: boolean; projects: ProjectAccess[] };

/** Where this person stands for each project, read from the server and refreshed while a request is waiting. */
export function useAccessStatus(enabled: boolean) {
  const [status, setStatus] = useState<AccessStatus | null>(null);
  const [error, setError] = useState("");
  const refresh = usePoll(
    () => api<AccessStatus>(`${BASE}/status`),
    (next) => {
      setError("");
      setStatus(next);
    },
    { enabled, key: "access-status", interval: 5000, onError: (e) => setError(errorMessage(e)) },
  );
  useEffect(() => {
    if (enabled) refresh();
  }, [enabled]); // eslint-disable-line react-hooks/exhaustive-deps
  return { status, error, refresh };
}

/** Ask the Super User for access to run tests on one project, and show where the request stands. */
export function RequestAccess({ status, refresh }: { status: AccessStatus; refresh: () => void }) {
  const rows = status.projects.filter((p) => p.state !== "default" && p.state !== "granted");
  const [projectId, setProjectId] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chosen = rows.find((p) => p.project_id === projectId) ?? rows.find((p) => p.can_request) ?? rows[0];
  const send = async () => {
    if (!chosen) return;
    setBusy(true);
    setError("");
    try {
      await api(`${BASE}/requests`, json({ project_id: chosen.project_id, reason }));
      setReason("");
      refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
    setBusy(false);
  };
  if (!rows.length) return null;
  const pending = rows.filter((p) => p.state === "pending");
  return (
    <Panel title="Request access" description="Running tests needs the Super User's approval for each project.">
      <div className="stack-v gap-sm">
        {error && <Note tone="bad" role="alert">{error}</Note>}
        {pending.map((p) => (
          <Note key={p.project_id} tone="info" role="status">
            {p.name}: {SENT}
          </Note>
        ))}
        {rows.filter((p) => p.state === "rejected" || p.state === "revoked").map((p) => (
          <Note key={p.project_id} tone="warn" role="status">
            {p.name}: {p.state === "rejected" ? "Access rejected." : "Access revoked."}
            {p.decision_reason ? ` Reason: ${p.decision_reason}` : ""}
          </Note>
        ))}
        {rows.some((p) => p.can_request) && (
          <>
            <div className="field">
              <label htmlFor="fa-project">Project</label>
              <select id="fa-project" value={chosen?.project_id ?? ""} onChange={(e) => setProjectId(e.target.value)}>
                {rows.map((p) => (
                  <option key={p.project_id} value={p.project_id}>{p.name}{p.state === "pending" ? " · waiting for approval" : ""}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="fa-reason">Why you need it (optional)</label>
              <textarea id="fa-reason" rows={2} maxLength={400} value={reason} onChange={(e) => setReason(e.target.value)} />
            </div>
            <button type="button" className="btn primary" disabled={busy || !chosen?.can_request} onClick={() => void send()}>
              {busy ? "Sending…" : "Request access"}
            </button>
          </>
        )}
      </div>
    </Panel>
  );
}

/** Notices when a waiting request becomes a decision, so the page unlocks or explains without a new sign-in. */
export function useDecisionNotice(status: AccessStatus | null) {
  const before = useRef<Record<string, string>>({});
  const [text, setText] = useState("");
  useEffect(() => {
    if (!status) return;
    for (const p of status.projects) {
      const was = before.current[p.project_id];
      if (was === "pending" && p.state === "granted") setText(`Access granted. You can now run functional tests on ${p.name}.`);
      if (was === "pending" && p.state === "rejected") setText(`Access rejected.${p.decision_reason ? ` Reason: ${p.decision_reason}` : ""}`);
      before.current[p.project_id] = p.state;
    }
  }, [status]);
  return text;
}

type Row = {
  request_id: string;
  project_id: string;
  project_name: string;
  requester: { account_id: string; name: string; email?: string };
  role: string;
  reason: string;
  status: "pending" | "approved" | "rejected" | "revoked";
  requested_at: string;
  decided_at: string | null;
  decided_by: { name: string } | null;
  decision_reason: string;
};
type Listing = { counts: Record<string, number>; requests: Row[] };

/** The Super User's page for requests: who asked for what, and the decision to grant, refuse or withdraw. */
export function AccessManagement({ onCount }: { onCount?: (pending: number) => void }) {
  const [list, setList] = useState<Listing | null>(null);
  const [error, setError] = useState("");
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const refresh = usePoll(
    () => api<Listing>(`${BASE}/requests`),
    (next) => {
      setError("");
      setList(next);
      onCount?.(next.counts?.pending ?? 0);
    },
    { enabled: true, key: "access-requests", interval: 5000, onError: (e) => setError(errorMessage(e)) },
  );
  useEffect(() => refresh(), []); // eslint-disable-line react-hooks/exhaustive-deps
  const decide = useCallback(
    async (row: Row, verb: "approve" | "reject" | "revoke") => {
      setBusy(row.request_id + verb);
      setError("");
      try {
        await api(`${BASE}/requests/${row.request_id}/${verb}`, json({ reason: reasons[row.request_id] ?? "" }));
        refresh();
      } catch (e) {
        setError(errorMessage(e));
      }
      setBusy("");
    },
    [reasons, refresh],
  );
  const counts = list?.counts ?? {};
  const rows = list?.requests ?? [];
  const section = (status: Row["status"][], title: string) => {
    const shown = rows.filter((r) => status.includes(r.status));
    if (!shown.length) return null;
    return (
      <div className="stack-v gap-sm">
        <b>{title}</b>
        <ul className="stack-v gap-sm" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {shown.map((r) => (
            <li key={r.request_id} className="card" style={{ padding: "0.6rem 0.8rem" }}>
              <div className="row between" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
                <div>
                  <b>{r.requester.name}</b> <span className="meta">{r.requester.email}</span>
                  <div className="meta">{r.role} · {r.project_name} · {new Date(r.requested_at).toLocaleString()}</div>
                  {r.reason && <div className="meta">“{r.reason}”</div>}
                  {r.decided_by && (
                    <div className="meta">{r.status} by {r.decided_by.name}{r.decision_reason ? ` · ${r.decision_reason}` : ""}</div>
                  )}
                </div>
                <div className="stack-v gap-sm" style={{ minWidth: "12rem" }}>
                  <Status value={r.status} />
                  {(r.status === "pending" || r.status === "approved") && (
                    <>
                      <input
                        aria-label={`Reason for ${r.requester.name}`}
                        placeholder={r.status === "pending" ? "Reason (optional)" : "Reason for withdrawing (optional)"}
                        maxLength={400}
                        value={reasons[r.request_id] ?? ""}
                        onChange={(e) => setReasons({ ...reasons, [r.request_id]: e.target.value })}
                      />
                      <div className="row gap-sm">
                        {r.status === "pending" ? (
                          <>
                            <button type="button" className="btn primary sm" disabled={!!busy} onClick={() => void decide(r, "approve")}>Approve</button>
                            <button type="button" className="btn sm" disabled={!!busy} onClick={() => void decide(r, "reject")}>Reject</button>
                          </>
                        ) : (
                          <button type="button" className="btn sm" disabled={!!busy} onClick={() => void decide(r, "revoke")}>Revoke access</button>
                        )}
                      </div>
                    </>
                  )}
                </div>
              </div>
            </li>
          ))}
        </ul>
      </div>
    );
  };
  return (
    <Panel
      title={`Access requests${counts.pending ? ` · ${counts.pending} waiting` : ""}`}
      description="Approving gives one person the right to run tests on one project. It changes no role and skips no application authorization."
    >
      <div className="stack-v gap-md">
        {error && <Note tone="bad" role="alert">{error}</Note>}
        {list && rows.length === 0 && <p className="meta">Nobody has asked for access.</p>}
        {section(["pending"], "Waiting for a decision")}
        {section(["approved"], "Has access")}
        {section(["rejected", "revoked"], "Decided")}
      </div>
    </Panel>
  );
}
