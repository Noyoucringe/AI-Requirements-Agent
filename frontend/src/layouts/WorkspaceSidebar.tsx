import { Lock } from "lucide-react";
import { pageAllowed, visiblePages } from "../access/route";
import type { WorkspaceDef } from "../workspaces/types";

/** The navigation of one workspace. Groups and items come from that workspace's own definition. */
export function WorkspaceSidebar({
  def,
  held,
  current,
  onOpen,
}: {
  def: WorkspaceDef;
  held: Set<string>;
  current: string;
  onOpen: (key: string) => void;
}) {
  const pages = visiblePages(def, held);
  const groups = [...new Set(pages.map((p) => p.group))];
  return (
    <>
      {groups.map((g) => (
        <div key={g}>
          <div className="grp-title">{g}</div>
          {pages
            .filter((p) => p.group === g)
            .map((p) => {
              const ok = pageAllowed(p, held);
              const Icon = p.icon;
              return (
                <button
                  key={p.key}
                  type="button"
                  className={"ni" + (current === p.key ? " on" : "") + (!ok || (!p.native && !p.view && p.key !== def.home) ? " dim" : "")}
                  aria-current={current === p.key ? "page" : undefined}
                  aria-disabled={!ok || undefined}
                  title={ok ? p.label : p.locked}
                  onClick={() => ok && onOpen(p.key)}
                >
                  <Icon aria-hidden />
                  <span className="lbl">{p.label}</span>
                  {!ok && <Lock className="lbl" aria-hidden />}
                  {ok && !p.native && !p.view && p.key !== def.home && <span className="soon">Soon</span>}
                </button>
              );
            })}
        </div>
      ))}
    </>
  );
}
