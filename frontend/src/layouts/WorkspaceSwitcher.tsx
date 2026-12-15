import { workspaceFor } from "../workspaces/registry";

/** Lists only the workspaces the server says this person holds. Choosing one changes the view, not the access. */
export function WorkspaceSwitcher({
  workspaces,
  current,
  onChoose,
}: {
  workspaces: { role_id: string; label: string }[];
  current: string;
  onChoose: (role: string) => void;
}) {
  if (workspaces.length < 2) {
    const only = workspaces[0];
    return only ? <span className="meta" aria-label="Workspace">{only.label}</span> : null;
  }
  return (
    <label className="ws-switch">
      <span className="sr-only">Workspace</span>
      <select className="select" value={current} onChange={(e) => onChoose(e.target.value)} aria-label="Switch workspace">
        {workspaces.map((w) => (
          <option key={w.role_id} value={w.role_id} title={workspaceFor(w.role_id)?.summary}>
            {w.label}
          </option>
        ))}
      </select>
    </label>
  );
}
