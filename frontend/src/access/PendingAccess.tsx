import { useState } from "react";
import { Clock, LogOut, RefreshCw, WifiOff } from "lucide-react";
import { api, errorMessage } from "../api";
import { Logo } from "../Brand";
import { Note } from "../ui";
import { usePoll } from "./poll";
import type { AccessMe } from "./model";

const TEXT = {
  heading: "Awaiting role assignment",
  message: "Please wait for the administrator to assign your role.",
  support:
    "Your account has been created successfully. You will receive access to your workspace once an administrator assigns your role and permissions.",
  waitingWorkspace: "Your role has been assigned. Please wait for the administrator to assign your workspace.",
};

/** True when the person may open a workspace: the server says active and lists one. */
export const isOpen = (me: AccessMe | null) =>
  !!me && (me.access ? me.access.state === "active" : true) && me.workspaces.length > 0;

/**
 * The only screen an account without an approved role and a workspace can reach. It holds no
 * navigation and requests nothing but the person's own status, once every few seconds, until
 * the server says the access is complete. The page never decides that itself.
 */
export function PendingAccess({
  me,
  onStatus,
  onSignOut,
}: {
  me: AccessMe;
  onStatus: (next: AccessMe) => void;
  onSignOut: () => void;
}) {
  const [offline, setOffline] = useState("");
  const [checking, setChecking] = useState(false);
  const accountId = me.account.account_id;
  const state = me.access?.state ?? "pending_role";

  const refresh = usePoll(
    () => api<AccessMe>("/access/me"),
    (next) => {
      setChecking(false);
      setOffline("");
      // A reply for another account (a stale response after switching) is never applied.
      if (next.account.account_id !== accountId) return;
      onStatus(next);
    },
    {
      enabled: true,
      key: accountId ?? "",
      onError: (error) => {
        setChecking(false);
        setOffline(errorMessage(error));
      },
    },
  );

  const headline =
    state === "awaiting_assignment"
      ? "Awaiting workspace assignment"
      : state === "suspended"
        ? "Account suspended"
        : state === "revoked"
          ? "Access removed"
          : state === "inconsistent"
            ? "Access needs review"
            : TEXT.heading;
  const message =
    state === "awaiting_assignment" ? TEXT.waitingWorkspace : me.access?.message || TEXT.message;
  const support = state === "pending_role" ? TEXT.support : "An administrator has been notified and will update your access.";

  return (
    <div className={"app" + (localStorage.getItem("studio-theme") === "dark" ? " dark" : "")}>
    <main className="pending" aria-labelledby="pending-title">
      <div className="pending-card">
        <Logo surface="light" height={30} className="pending-logo" />
        <span className="pending-icon" aria-hidden>
          <Clock />
        </span>
        <h1 id="pending-title">{headline}</h1>
        <p className="pending-msg" role="status">
          {message}
        </p>
        <p className="meta">{support}</p>
        <dl className="pending-who">
          <div>
            <dt>Name</dt>
            <dd>{me.account.name}</dd>
          </div>
          <div>
            <dt>Verified email</dt>
            <dd>{me.account.email}</dd>
          </div>
        </dl>
        {offline && (
          <Note tone="warn" role="alert">
            <WifiOff aria-hidden /> Connection problem: {offline}. Trying again automatically.
          </Note>
        )}
        <div className="row gap-sm pending-actions">
          <button
            className="btn"
            onClick={() => {
              setChecking(true);
              refresh();
            }}
            disabled={checking}
          >
            <RefreshCw aria-hidden /> {checking ? "Checking…" : "Refresh status"}
          </button>
          <button className="btn ghost" onClick={onSignOut}>
            <LogOut aria-hidden /> Sign out
          </button>
        </div>
        <p className="meta">This page checks automatically. You do not need to sign in again.</p>
      </div>
    </main>
    </div>
  );
}
