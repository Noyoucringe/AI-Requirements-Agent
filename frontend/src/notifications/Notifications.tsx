import { useEffect, useRef, useState } from "react";
import { Bell, Check, UserPlus } from "lucide-react";
import { api, errorMessage } from "../api";
import { usePoll } from "../access/poll";
import { Note } from "../ui";

export type NotificationRow = {
  notification_id: string;
  notification_type: string;
  target_account_id?: string;
  request_id?: string;
  target_email?: string;
  target_name?: string;
  title: string;
  message: string;
  status: "unread" | "read";
  action_required: boolean;
  action_completed_at?: string | null;
  created_at: string;
};
export type NotificationList = { items: NotificationRow[]; unread: number; unresolved: number };

/**
 * The signed-in administrator's own notifications, read from the server every few seconds. The
 * first answer only seeds what is already known; a toast is offered once for each row that
 * appears afterwards.
 */
export const FUNCTIONAL_NOTICES = "/functional-tests/access/notifications";
const isFunctional = (n: { notification_type: string }) => n.notification_type.startsWith("functional_access");
/** Read and mark-read paths of one notification: access notices live beside the functional testing records. */
const readPath = (n: NotificationRow) => (isFunctional(n) ? `${FUNCTIONAL_NOTICES}/${n.notification_id}/read` : `/notifications/${n.notification_id}/read`);

export function useNotifications(enabled: boolean, accountId: string, path = "/notifications") {
  const [list, setList] = useState<NotificationList>({ items: [], unread: 0, unresolved: 0 });
  const [error, setError] = useState("");
  const [fresh, setFresh] = useState<NotificationRow | null>(null);
  const known = useRef<Set<string> | null>(null);
  useEffect(() => {
    known.current = null;
    setList({ items: [], unread: 0, unresolved: 0 });
    setFresh(null);
  }, [accountId, enabled]);
  const refresh = usePoll(
    () => api<NotificationList>(path),
    (next) => {
      setError("");
      setList(next);
      if (known.current === null) {
        known.current = new Set(next.items.map((n) => n.notification_id));
        return;
      }
      const arrivals = next.items.filter(
        (n) => !known.current!.has(n.notification_id) && n.status === "unread" && (n.action_required || isFunctional(n)),
      );
      for (const n of next.items) known.current.add(n.notification_id);
      if (arrivals.length) setFresh(arrivals[0]);
    },
    { enabled, key: accountId + path, onError: (e) => setError(errorMessage(e)) },
  );
  // Seed what is already there at once, so the first poll cannot mistake an existing row for news.
  useEffect(() => {
    if (enabled) refresh();
  }, [enabled, accountId]); // eslint-disable-line react-hooks/exhaustive-deps
  return { list, error, fresh, dismiss: () => setFresh(null), refresh };
}

/** Two sources of notices shown in one list, newest first. */
export function mergeNotifications(a: NotificationList, b: NotificationList): NotificationList {
  const items = [...a.items, ...b.items].sort((x, y) => y.created_at.localeCompare(x.created_at));
  return { items, unread: a.unread + b.unread, unresolved: a.unresolved + b.unresolved };
}

/** A transient notice for a newly arrived notification. It is shown once and never re-queued. */
export function ArrivalToast({ row, onOpen, onClose }: { row: NotificationRow; onOpen: () => void; onClose: () => void }) {
  useEffect(() => {
    const t = setTimeout(onClose, 8000);
    return () => clearTimeout(t);
  }, [row.notification_id, onClose]);
  return (
    <div className="toast arrival" role="status">
      <UserPlus aria-hidden />
      <div>
        <b>{row.title}</b>
        <div className="meta">{row.message}</div>
        <button className="btn sm" onClick={onOpen}>
          {row.action_required ? "Review" : "Open"}
        </button>
      </div>
    </div>
  );
}

export function NotificationBell({
  list,
  error,
  onChanged,
  onAssign,
  onReview,
}: {
  list: NotificationList;
  error: string;
  onChanged: () => void;
  onAssign: (row: NotificationRow) => void;
  onReview?: (row: NotificationRow) => void;
}) {
  const [open, setOpen] = useState(false);
  const [failed, setFailed] = useState("");
  async function mark(path: string) {
    setFailed("");
    try {
      await api(path, { method: "POST" });
      onChanged();
    } catch (e) {
      setFailed(errorMessage(e));
    }
  }
  async function markAll() {
    setFailed("");
    try {
      await api("/notifications/read-all", { method: "POST" }).catch(() => undefined);
      await api(`${FUNCTIONAL_NOTICES}/read-all`, { method: "POST" }).catch(() => undefined);
      onChanged();
    } catch (e) {
      setFailed(errorMessage(e));
    }
  }
  return (
    <div className="profile">
      <button
        className="iconbtn bell"
        aria-label={list.unread ? `Notifications, ${list.unread} unread` : "Notifications"}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen(!open)}
      >
        <Bell />
        {list.unread > 0 && (
          <span className="badge-count" aria-hidden>
            {list.unread > 99 ? "99+" : list.unread}
          </span>
        )}
      </button>
      {open && (
        <div className="popover notif" role="dialog" aria-label="Notifications" onKeyDown={(e) => e.key === "Escape" && setOpen(false)}>
          <div className="row between notif-h">
            <b>Notifications</b>
            {list.unread > 0 && (
              <button className="btn ghost sm" onClick={() => void markAll()}>
                <Check aria-hidden /> Mark all read
              </button>
            )}
          </div>
          {(error || failed) && (
            <Note tone="warn" role="alert">
              {failed || `Notifications could not be refreshed: ${error}`}
            </Note>
          )}
          {list.items.length === 0 ? (
            <p className="meta notif-empty">No notifications.</p>
          ) : (
            <ul className="notif-list">
              {list.items.map((n) => (
                <li key={n.notification_id} className={n.status === "unread" ? "unread" : ""}>
                  <div className="grow">
                    <b>{n.title}</b>
                    <div className="meta">{n.message}</div>
                    <div className="meta">{new Date(n.created_at).toLocaleString()}</div>
                  </div>
                  <div className="stack-v gap-sm">
                    {n.action_required && !n.action_completed_at ? (
                      <button
                        className="btn sm primary"
                        onClick={() => {
                          if (n.status === "unread") void mark(readPath(n));
                          setOpen(false);
                          if (isFunctional(n)) onReview?.(n);
                          else onAssign(n);
                        }}
                      >
                        {isFunctional(n) ? "Review request" : "Assign Role"}
                      </button>
                    ) : isFunctional(n) ? null : (
                      <span className="meta">Completed</span>
                    )}
                    {n.status === "unread" && (
                      <button className="btn ghost sm" onClick={() => mark(readPath(n))}>
                        Mark read
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
