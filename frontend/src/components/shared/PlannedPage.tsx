import { Hammer, Lock } from "lucide-react";
import { Empty, PageHeader, Panel, Soon } from "../../ui";
import type { ActionDef, PageDef } from "../../workspaces/types";

/**
 * A page of a workspace whose capability is not built yet. It states that plainly, lists the
 * actions it will offer and the permission each needs, and shows no numbers or sample records.
 */
export function PlannedPage({ page, held, role }: { page: PageDef; held: Set<string>; role: string }) {
  const shown = (a: ActionDef) => !a.requires || held.has(a.requires);
  return (
    <>
      <PageHeader title={page.title ?? page.label} description={page.purpose} actions={<Soon label="Planned" />} />
      <Panel title="Not available yet" icon={Hammer}>
        <p className="t2">
          This part of the {role} workspace is planned. No data is shown because none exists yet, and
          nothing here changes records.
        </p>
      </Panel>
      {page.actions.length > 0 && (
        <Panel title="Actions planned for this page" description="Each action needs the permission shown.">
          <ul className="act-list" aria-label="Planned actions">
            {page.actions.map((a) => (
              <li key={a.label}>
                <div className="grow">
                  <p className="act-t">{a.label}</p>
                  <p className="meta">
                    {a.requires ? (shown(a) ? `Permission held: ${a.requires}` : `Needs ${a.requires}`) : "No extra permission"}
                  </p>
                </div>
                <button type="button" className="btn sm" disabled>
                  Soon
                </button>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </>
  );
}

export function LockedPage({ page }: { page: PageDef }) {
  return (
    <>
      <PageHeader title={page.label} />
      <Empty icon={Lock} title="Not part of this role">
        {page.locked}
      </Empty>
    </>
  );
}
