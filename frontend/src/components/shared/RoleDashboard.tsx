import type { LucideIcon } from "lucide-react";
import { AlertTriangle } from "lucide-react";
import { Note, PageHeader, Panel, Soon } from "../../ui";
import { holdsAny, scopesOf } from "../../access/model";
import type { DashboardProps } from "../../workspaces/types";

export type Tile = { icon: LucideIcon; label: string; value: string | number; note?: string };

/**
 * The shared dashboard frame. A workspace passes its own tiles, derived only from the caller's
 * authorized data. A figure that cannot be read is shown as a dash, never as zero.
 */
export function RoleDashboard({
  props,
  title,
  description,
  tiles,
  children,
}: {
  props: DashboardProps;
  title: string;
  description: string;
  tiles: Tile[];
  children?: React.ReactNode;
}) {
  const { def, me, held, go, catalogError } = props;
  const scopes = scopesOf(me, def.role);
  return (
    <>
      <PageHeader title={title} description={description} />
      {catalogError && (
        <div className="mb">
          <Note tone="bad" role="alert">
            Some figures could not be loaded: {catalogError} They are unavailable, not zero.
          </Note>
        </div>
      )}
      <section className="metrics" aria-label={`${def.label} metrics`}>
        {tiles.map(({ icon: Icon, label, value, note }) => (
          <div className="metric" key={label}>
            <span className="m-l">
              <Icon aria-hidden />
              {label}
            </span>
            <span className={"m-v" + (value === "–" ? " m-na" : "")}>{value}</span>
            {note && <span className="meta">{note}</span>}
          </div>
        ))}
      </section>
      {children}
      <div className="cc-grid">
        <Panel title="Where you hold this role" description="Context comes from your memberships.">
          {scopes.length ? (
            <ul className="act-list" aria-label="Role scopes">
              {scopes.map((s) => (
                <li key={s.membership_id}>
                  <div className="grow">
                    <p className="act-t">{s.scope_name || s.scope_id}</p>
                    <p className="meta">{s.scope_type}</p>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="meta">
              <AlertTriangle aria-hidden /> No membership for this role.
            </p>
          )}
        </Panel>
        <Panel title="Available actions" description="Enabled only when built and permitted.">
          <ul className="act-list" aria-label="Available actions">
            {def.pages
              .filter((p) => !p.locked && p.actions.length > 0 && holdsAny(held, p.anyOf))
              .flatMap((p) => p.actions.map((a) => ({ a, p })))
              .slice(0, 8)
              .map(({ a, p }) => {
                const allowed = !a.requires || held.has(a.requires);
                const ready = !!p.native && !!a.opens && allowed;
                return (
                  <li key={p.key + a.label}>
                    <div className="grow">
                      <p className="act-t">{a.label}</p>
                      <p className="meta">{p.label}</p>
                    </div>
                    {ready ? (
                      <button type="button" className="btn sm" onClick={() => go(a.opens!)}>
                        Open
                      </button>
                    ) : (
                      <Soon label={allowed ? "Soon" : "No permission"} />
                    )}
                  </li>
                );
              })}
          </ul>
        </Panel>
      </div>
    </>
  );
}
